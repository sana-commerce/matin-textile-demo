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


## Customer credit control — Migration 0011

Credit enforcement is opt-in per customer account to preserve existing cash-sale workflows. Each enabled account has an explicit credit currency and limit. Before an order reserves inventory, the service calculates exposure from the customer's other open confirmed orders in that currency.

- If projected exposure is within the limit, confirmation proceeds normally.
- If the limit would be exceeded, or the order currency differs from the account's credit currency, the order moves to `pending_credit_approval` and no stock is reserved.
- Credit terms can be configured through `configure_customer_credit_terms(...)`; the current exposure and remaining credit are available through `get_customer_credit_summary(...)`.
- A manager can approve or reject the request only with a recorded reason; the actor, time and decision are audited.
- An approved exception can then be confirmed and reserve stock; a rejected order cannot be confirmed.

Current exposure includes confirmed, processing and partially delivered sales orders. It does not yet include posted invoices, payments, credit notes, overdue receivables or external guarantees; those will be integrated with the receivables/payables and invoicing engines before this is used as a complete credit-risk calculation.


**مجوزها:** سرویس‌های تأیید/رد، شناسه عامل عملیات را در ممیزی ثبت می‌کنند؛ کنترل اینکه عامل واقعاً مجوز `sales.credit.approve` یا `sales.credit.reject` دارد باید در لایه احراز هویت/مجوز API یا رابط مدیریتی اعمال شود. فراخوانی مستقیم این سرویس‌ها بدون لایه مجوز، برای محیط عملیاتی مجاز نیست.
