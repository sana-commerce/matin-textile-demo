# SANA Purchasing & Supplier Engine — increment 0017

## Delivered in migration 0017

- Organization-scoped supplier accounts linked to canonical people records.
- Supplier classification, settlement terms in days, currency, active status and memo.
- Purchase orders with branch scope, supplier, currency, order/expected dates, notes and immutable line price/quantity snapshots.
- Partial and complete physical goods receipts against approved purchase orders.
- Every received item is registered as its own inventory lot/roll and append-only inventory movement.
- Received lots enter `inspection_hold`; they do not become available for sales or production merely because they arrived.
- Receipt quantities are checked cumulatively against each purchase-order line, preventing over-receipt.
- Organization, supplier, stock item, branch and receiving location scope is validated in service functions.
- Supplier, purchase-order and goods-receipt events are audited.

## Service entry points

- `create_supplier_account(...)`
- `create_purchase_order(...)`
- `receive_purchase_order(...)`
- `create_supplier_return(...)`
- `post_supplier_return(...)`

Purchase orders are currently created as approved records after complete line validation; a separate draft-edit/approval workflow and role authorization layer remain future work.

## Accounting boundary

Migration 0017 deliberately records the commercial commitment and physical arrival only. It does **not** create a supplier payable or journal entry at purchase-order creation or goods receipt. A supplier invoice/bill must be captured and validated independently before AP recognition, due-date calculation or settlement. This prevents an order or an un-invoiced delivery from silently becoming a booked liability.

Supplier bills, invoice matching against purchase orders and receipts, organization-specific AP account mapping, balanced journal posting, supplier aging, credit notes and payment allocation are now implemented in the Supplier Payables Engine. Cash, bank and outgoing-check settlement reuse the existing treasury/check lifecycle rather than creating a parallel payment ledger.

## Current limitations

- Supplier debit notes/claims, replacement deliveries, freight and landed-cost allocation, and multi-currency FX remain future work.
- Purchase-order draft editing, approval delegation and role authorization remain future work.
- The current return workflow is whole-lot traceable and quantity-based; partial physical roll splitting and supplier claim evidence capture are not yet delivered.
- Role/permission checks must be enforced at the API boundary before commercial use.

This is a backend foundation increment, not a production-ready purchasing module.
