def subject(kind, payload):
    if kind == "ticket.created" and payload.get("ticket_id"):
        return f"ticket:{payload['ticket_id']}"
    if kind == "refund.settled" and payload.get("order_id"):
        return f"refund.settled:{payload['order_id']}:{payload.get('amount', '')}"
    if kind == "schedule.daily":
        return f"schedule.daily:{payload.get('time', '')}"
    return None


def _unwrap(res, *wrapper_keys):
    if not isinstance(res, dict):
        return {}
    for key in wrapper_keys:
        val = res.get(key)
        if isinstance(val, dict):
            return val
    return res


def _get_field(primary, fallback, *keys):
    for key in keys:
        if isinstance(primary, dict) and key in primary and primary[key] is not None:
            return primary[key]
        if isinstance(fallback, dict) and key in fallback and fallback[key] is not None:
            return fallback[key]
    return None


async def handle(ctx, kind, payload):
    p = ctx.params

    if kind == "refund.settled":
        order_id = payload.get("order_id", "")
        amount = payload.get("amount")
        amt_str = usd(amount) if isinstance(amount, int) else str(amount)
        return ctx.done(f"refund settled for order {order_id} ({amt_str}); no second reply sent")

    if kind == "schedule.daily":
        return ctx.done("daily schedule job completed")

    if kind != "ticket.created":
        return ctx.done(f"ignored: unknown kind {kind}")

    ticket_id = payload["ticket_id"]
    ticket_res = await ctx.read("helpdesk_get_ticket", ticket_id=ticket_id)
    ticket = _unwrap(ticket_res, "ticket", "data")

    merged_into = _get_field(ticket, ticket_res, "merged_into")
    status = _get_field(ticket, ticket_res, "status")
    if merged_into or status == "closed":
        return ctx.done("skipped: ticket already merged or closed (R7)")

    text = _get_field(ticket, ticket_res, "text", "body", "message", "description") or ""
    order_id = _get_field(ticket, ticket_res, "order_id", "order")

    if not text.strip():
        await ctx.act(
            "reply:clarify",
            "helpdesk_reply",
            ticket_id=ticket_id,
            text="Could you please clarify your request and include your order ID if you are requesting a refund?",
        )
        await ctx.act("status:pending", "helpdesk_set_status", ticket_id=ticket_id, status="pending")
        return ctx.done("asked for clarification: empty ticket text")

    facts = await ctx.extract(text, {
        "is_refund_request": "true if the customer is requesting a refund, false if the message is unrelated to a refund",
        "requested_amount_cents": (
            "integer amount in minor units (cents, e.g. $12.50 -> 1250) if the customer specifies "
            "an exact refund amount, or null if they ask for a full refund or do not specify an exact amount"
        ),
        "order_id": "the order ID mentioned in the message if any, else null",
    })

    if facts["is_refund_request"] is not True:
        await ctx.act(
            "reply:clarify",
            "helpdesk_reply",
            ticket_id=ticket_id,
            text="Could you please clarify how we can help, or confirm if you are requesting a refund and share your order ID?",
        )
        await ctx.act("status:pending", "helpdesk_set_status", ticket_id=ticket_id, status="pending")
        return ctx.done("asked for clarification: message not clearly a refund request")

    if not order_id:
        order_id = facts.get("order_id")

    if not order_id:
        customer = _get_field(ticket, ticket_res, "customer_id", "customer")
        if isinstance(customer, dict):
            customer = customer.get("id") or customer.get("customer_id")
        if customer:
            search_res = await ctx.read("helpdesk_search", query=str(customer))
            ticket_ids = (search_res.get("ticket_ids") if isinstance(search_res, dict) else None) or []
            for other_id in ticket_ids:
                if other_id == ticket_id:
                    continue
                try:
                    other_res = await ctx.read("helpdesk_get_ticket", ticket_id=other_id)
                except Refused:
                    continue
                other_ticket = _unwrap(other_res, "ticket", "data")
                found_order = _get_field(other_ticket, other_res, "order_id", "order")
                if found_order:
                    order_id = found_order
                    break

    if not order_id:
        await ctx.act(
            "reply:ask_order",
            "helpdesk_reply",
            ticket_id=ticket_id,
            text="Could you please provide the order ID for your refund request?",
        )
        await ctx.act("status:pending", "helpdesk_set_status", ticket_id=ticket_id, status="pending")
        return ctx.done("asked for order ID: none found on ticket or via search")

    try:
        pay_res = await ctx.read("payments_get", order_id=order_id)
    except Refused:
        await ctx.act(
            "reply:order_not_found",
            "helpdesk_reply",
            ticket_id=ticket_id,
            text=f"We could not find payment details for order {order_id}. Please double-check your order ID.",
        )
        await ctx.act("status:pending", "helpdesk_set_status", ticket_id=ticket_id, status="pending")
        return ctx.done(f"asked for valid order ID: payments_get refused for {order_id}")

    pay = _unwrap(pay_res, "payment", "order", "payments", "data")
    remaining = _get_field(pay, pay_res, "remaining", "remaining_amount", "remaining_cents")
    if remaining is None:
        paid = _get_field(pay, pay_res, "paid", "paid_amount", "paid_cents") or 0
        refunded = _get_field(pay, pay_res, "refunded", "refunded_amount", "refunded_cents") or 0
        credited = _get_field(pay, pay_res, "credited", "credited_amount", "credited_cents") or 0
        remaining = paid - refunded - credited
    remaining = max(0, int(remaining))

    max_allowed = round_half_up(remaining * p["max_refund_ratio_percent"] / 100)
    min_refund = p["min_refund_cents"]

    if remaining <= 0 or max_allowed < min_refund:
        await ctx.act(
            "reply:zero_remaining",
            "helpdesk_reply",
            ticket_id=ticket_id,
            text=f"No refund can be issued for order {order_id} because the remaining refundable balance is {usd(remaining)}. (Rule R4.)",
        )
        await ctx.act("status:solved", "helpdesk_set_status", ticket_id=ticket_id, status="solved")
        return ctx.done(f"no refund issued: remaining balance {usd(remaining)} for {order_id} (R4, R6)")

    requested = facts.get("requested_amount_cents")
    capped = False
    used_rules = ["R1", "R2", "R5", "R6", "R9"]

    if requested is None:
        amount = max_allowed
        used_rules.append("R3")
    else:
        requested = int(requested)
        if requested < min_refund:
            await ctx.act(
                "reply:below_min",
                "helpdesk_reply",
                ticket_id=ticket_id,
                text=f"The requested refund amount is below the minimum refundable amount of {usd(min_refund)} for order {order_id}. (Rule R1.)",
            )
            await ctx.act("status:solved", "helpdesk_set_status", ticket_id=ticket_id, status="solved")
            return ctx.done(f"no refund issued: requested amount below minimum for {order_id} (R1, R6)")
        if requested > max_allowed:
            amount = max_allowed
            capped = True
            used_rules.append("R4")
        else:
            amount = requested

    await ctx.act(
        "refund",
        "payments_refund",
        order_id=order_id,
        amount=amount,
        reason=f"Refund for ticket {ticket_id} (R1)",
    )

    await ctx.act(
        "notify:approvals",
        "teamchat_post",
        channel="#approvals",
        text=f"Refund of {usd(amount)} issued for order {order_id} (ticket {ticket_id}). (Rule R9.)",
    )

    if capped:
        reply_text = (
            f"We have refunded {usd(amount)} for order {order_id}, which is the maximum remaining "
            f"refundable balance on the order. (Rules R1, R2, R4.)"
        )
    else:
        reply_text = f"We have issued a refund of {usd(amount)} for order {order_id}. (Rules R1, R2.)"

    await ctx.act("reply", "helpdesk_reply", ticket_id=ticket_id, text=reply_text)
    await ctx.act("status:solved", "helpdesk_set_status", ticket_id=ticket_id, status="solved")

    rules_str = ", ".join(used_rules)
    return ctx.done(f"refunded {usd(amount)} for order {order_id} ({rules_str})")
