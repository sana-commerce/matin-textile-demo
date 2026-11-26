# SANA Goods Receipt Quality Inspection — increment 0020

## Purpose
Supplier deliveries enter inventory as physically received stock, but are not sellable or reservable until quality inspection is completed. This is important for textile rolls, where shade, width, weave, defects and lot identity may need review.

## Delivered workflow
- Each purchase receipt line is linked to its own inventory lot/roll.
- `inspect_purchase_receipt(...)` records one explicit outcome for every line on a receipt:
  - `accepted`: the lot becomes `available` and may be reserved or sold.
  - `quarantined`: the lot remains physically on hand but is held from normal allocation pending further review.
  - `rejected`: the lot remains traceable in stock but is blocked from normal allocation.
- Every line must be decided exactly once; partial decisions, omitted lines and duplicate line decisions are rejected.
- The receipt transitions from `inspection_pending` to `inspection_completed`.
- Each lot outcome and receipt completion are written to the audit log.
- Inspection does not create a supplier payable; supplier invoice recognition remains a separate accounting workflow.

## Service entry point
`inspect_purchase_receipt(receipt_id=..., decisions=[{"receipt_line_id": "...", "outcome": "accepted|quarantined|rejected"}], actor_user_id=..., memo=...)`

## Deliberate limitation
This increment applies a single quality outcome to a whole receipt line/lot. It does not split one physical roll into accepted and rejected segments. If a roll has mixed quality, record separate physical lot/roll identities or keep the entire roll quarantined until a dedicated split-and-trace workflow is implemented. Supplier returns, debit notes, photos/evidence and inspection checklists remain subsequent increments.

## Operational rule
Only `available` lots can be reserved by the inventory reservation service. Quarantined and rejected lots remain visible for traceability and must not be treated as sellable stock.

## Validation and transaction safety

- Inspection decisions must cover every receipt line exactly once; missing, duplicate, or extra line decisions are rejected.
- The receipt and all affected lots are locked during inspection. The operation is committed as one transaction, so a failed validation leaves every lot on inspection hold.
- A receipt can be inspected only once. Repeated submissions are rejected rather than silently changing a previous quality decision.
- Automated integration tests cover mixed outcomes, incomplete-decision rollback, and duplicate-inspection rejection.
