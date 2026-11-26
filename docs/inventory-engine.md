# SANA Inventory Engine — increment 0003

## Delivered domain foundation

- Organization-scoped stock items with SKU, base unit and lot/serial tracking flags.
- Branch-aware stock locations.
- Physical inventory lots, including independent roll/lot code and color code.
- Quantity precision of three decimal places, suitable for fabric meterage.
- Append-only movement ledger with source references and actor.
- Reservations separated from physical on-hand quantity.
- Atomic receipt, reserve, release and fulfillment service operations.
- Audit events for each material stock action.

## Invariants

- Every stock item and location used for a receipt must be active and belong to the same organization.
- A lot's reserved quantity cannot exceed its on-hand quantity.
- Only quality-available lots can be reserved.
- Reservations reduce available quantity, not on-hand quantity.
- Fulfillment reduces on-hand and reserved balances and creates an issue movement in the same transaction.
- Released/fulfilled reservations cannot be processed again.
- Quantities use Decimal values, never binary floating-point values.
- Database constraints also reject negative balances and zero-quantity movements.

## Not yet delivered

- Inter-warehouse transfer workflow (including in-transit state).
- Cycle counting and controlled stock adjustments.
- Defect/quality hold and uncut-roll return workflows.
- Purchase receiving and sales dispatch integration.
- Production consumption and output receipts.
- Serial-level roll splitting/merging and traceability.
- PostgreSQL integration tests and migration execution against a provisioned database.

The engine is a domain/service foundation; it is not yet wired into the legacy demo screens or approved for live operations.
