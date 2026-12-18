# Contract check shop: contract-check-shop-15de4e2f

The app processes incoming customer support tickets by refunding the requested amount up to the order's remaining paid balance. After issuing the refund, it replies to the customer on the helpdesk ticket and marks the ticket as solved.

Version 1.1.0, built from `mold/mold.json` (mold version 2) by the Verified Delivery Harness. Nobody edits this repository by hand: the code is regenerated from the mold.

## Rules

- **R1** For each ticket requesting a refund, the app refunds the requested amount up to and including 100% of the remaining paid amount on the order (at least min_refund_cents). _(source: confirmed:sam:refund_rules_sam)_
- **R2** After issuing a refund, the app sends a reply to the customer on the helpdesk ticket using helpdesk_reply confirming the refunded amount and order ID. _(source: request)_
- **R3** If the ticket does not specify an exact refund amount, the app assumes the usual case of a full refund of the remaining paid amount on the order and proceeds without asking. _(source: default)_
- **R4** If the requested refund amount exceeds the remaining refundable amount on the order, the app caps the refund at the remaining amount (if greater than 0) and informs the customer; if the remaining amount is 0, no refund is issued and the customer is informed. _(source: confirmed:sam:refund_rules_sam)_
- **R5** No human approval is required for refunds within the remaining paid amount; all valid refunds are processed automatically without calling teamchat_request_approval. _(source: default)_
- **R6** After processing a refund and replying to the customer, the app sets the ticket status to solved using helpdesk_set_status. _(source: default)_
- **R7** If the ticket is already merged (merged_into is present) or closed, the app skips replying and does not issue a refund. _(source: default)_
- **R8** If the same delivery or request id is delivered more than once, the app treats it idempotently and does not issue a duplicate refund or duplicate customer reply. _(source: default)_
- **R9** After issuing a refund, the app also posts a notification of the refund in the #approvals channel. _(source: change:check-change-1)_

## Decisions taken where nobody answered

- **missing_amount_usual_case** When a refund ticket omits the exact amount, assume the usual case of a full refund of the remaining paid balance on the order and proceed. Reason: Sam did not specify whether to ask when an amount is omitted; stopping to ask leaves work undone, whereas assuming full remaining balance fulfills standard refund requests.
- **cap_at_remaining_balance** If the requested amount exceeds the remaining paid amount, cap the refund at the remaining balance (when > 0) and inform the customer; if remaining is 0, do not call payments_refund and inform the customer. Reason: payments_refund rejects amounts above remaining (exceeds_remaining), and Sam stated 'up to what they paid' without specifying whether to cap or reject.
- **no_human_approval** Process all valid refunds automatically without requesting teamchat approval. Reason: Sam did not provide an approval threshold or channel when asked; the alternative was inventing an arbitrary dollar limit.
- **ticket_status_solved** Set the ticket status to 'solved' after issuing the refund and replying. Reason: Sam did not specify a final status among open, pending, solved, or closed; 'solved' marks the request complete while allowing customer follow-up.
- **reply_wording** Reply with a concise confirmation stating the refunded amount and order ID. Reason: Sam did not provide exact reply wording; the alternative was a generic message omitting the amount or order ID.
- **merged_or_closed_ticket** Skip tickets that are already merged or closed without calling payments_refund or helpdesk_reply. Reason: helpdesk_reply fails on merged tickets (ticket_merged), and Sam did not specify duplicate-ticket handling; skipping prevents errors and double refunds.
- **missing_order_or_unclear_message** If no order_id is present on the ticket and none is found via helpdesk_search, or the ticket text is unrelated to a refund, do not call payments_refund and reply asking for the order ID or clarification. Reason: No rule specified how to handle missing order IDs or non-refund inquiries; avoiding payment calls prevents erroneous refunds.
- **refund_settled_noop** Handle refund.settled webhooks without sending a second customer reply. Reason: Sam did not specify whether to wait for settlement before replying; replying upon refund initiation avoids delaying customer confirmation.

## Gate

25 of 25 checks passed. The checks are kept outside this repository.

## Layout

```
README.md          this file: the client's rules and the gate's verdict
RELEASES.md        every released version, its mold, gate result and commit
mold/mold.json     what discovery learned: rules, numbers, decisions taken where nobody answered
app/handler.py     the product: handle(ctx, kind, payload) decides and acts on each piece of work
issues/            one file per issue; every commit names its issue and the run that made it
product.json       what the console shows: rules, numbers, releases, known gaps
backend/           the console's API (FastAPI, Docker)
frontend/          the console's pages (React, Tailwind, Vite, Docker)
docker-compose.yml both on your machine: docker compose up --build, then http://localhost:8080
render.yaml        the backend on Render          netlify.toml   the frontend on Netlify
```

The harness deploys a released version itself: it loads `app/handler.py` at the tagged commit, runs it beside the
previous version, and passes live work to it. The checks that guard a release are kept outside this repository.
