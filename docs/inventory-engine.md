# SANA Inventory Engine — increment 0003

## Delivered domain foundation

- Organization-scoped stock items with SKU, base unit and lot/serial tracking flags.
- Branch-aware stock locations.
- Physical inventory lots, including independent roll/lot code and color code.
- Quantity precision of three decimal places, suitable for fabric meterage.
- Append-only movement ledger with source references and actor.
- Reservations separated from physical on-hand quantity.
- Atomic receipt, reserve, release and fulfillment service operations.
- Controlled inter-location transfers with draft, dispatched/in-transit, partially received, received and cancelled states.
- Full-location or selected-lot cycle counts with system-quantity snapshots, physical count entry, variance review and controlled posting.
- Transfer receipts create new destination lot identities while preserving source-lot, color, quality status and append-only movement traceability.
- Audit events for each material stock action.

## Invariants

- Every stock item and location used for a receipt must be active and belong to the same organization.
- A lot's reserved quantity cannot exceed its on-hand quantity.
- Only quality-available lots can be reserved.
- Reservations reduce available quantity, not on-hand quantity.
- Fulfillment reduces on-hand and reserved balances and creates an issue movement in the same transaction.
- Transfer dispatch removes quantity from source on-hand; quantity remains in transit until a destination receipt is recorded.
- Transfer receipt creates a destination lot and positive movement; partial receipts remain traceable to the original source lot and transfer document.
- Reserved quantity cannot be transferred, and dispatch rechecks availability after draft creation.
- Released/fulfilled reservations cannot be processed again.
- Quantities use Decimal values, never binary floating-point values.
- Database constraints also reject negative balances and zero-quantity movements.

## Service entry points

- `create_inventory_transfer(...)`, `dispatch_inventory_transfer(...)`, `receive_inventory_transfer(...)`, `cancel_inventory_transfer(...)`
- `create_inventory_count(...)`, `record_inventory_count(...)`, `submit_inventory_count(...)`, `post_inventory_count(...)`, `cancel_inventory_count(...)`
- `get_inventory_balance_report(...)` returns lot-level on-hand, reserved and sellable balances, location totals and quantities still in transit.

## Not yet delivered

- Cycle counting and controlled stock adjustments.
- Partial roll splitting/merging and detailed serial-level lineage.
- Full production consumption and finished-output integration with inventory.
- Serial-level roll splitting/merging and traceability.
- Loss/damage-in-transit workflows and automatic transfer reconciliation.
- Counts reject posting if the counted stock moved after the snapshot; full-location counts also detect new receipts into the location. A new count is required instead of applying stale variances.

The engine is a domain/service foundation; it is not yet wired into the legacy demo screens or approved for live operations.
