# SANA Sales & CRM Engine — increment 0004

## Delivered domain foundation

- Organization-scoped customer accounts linked to canonical people records.
- Customer relationship type and lifecycle status fields.
- Customer credit limit and payment-term fields.
- General and customer-specific price lists.
- Quantity-tiered price list entries with validity windows and currency.
- Draft sales orders and line items with fractional quantities and integer minor-unit prices.
- Customer-specific pricing takes precedence over a general price list.
- Order confirmation reserves physical stock across eligible lots using FIFO receipt order.
- Each order-line reservation is linked to its originating inventory reservation.

## Invariants

- A customer account and stock item must belong to the same organization as the order.
- Only draft orders can be edited or confirmed.
- An order must contain at least one line before confirmation.
- Order quantities use three decimal places; money uses integer minor units.
- Confirmation reserves all order lines atomically. If any line lacks stock, the transaction rolls back and no partial confirmation remains.
- Only quality-available inventory lots contribute to sales availability.
- Customer-specific active price lists are preferred over general price lists.

## Not yet delivered

- Full customer lifecycle automation, sales activities and opportunity pipeline.
- Discounts, taxes, commissions, freight and multi-currency conversion.
- Credit exposure calculation and approval workflow against customer credit limits.
- Quote/proforma/invoice generation and sequential document numbering.
- Dispatch, delivery confirmation, returns and credit notes.
- Customer portal/API integration and permissions.
- PostgreSQL integration and end-to-end tests against a provisioned database.

This increment is a backend domain/service foundation. It is not yet wired into the legacy demo screens or ready for live commercial operations.
