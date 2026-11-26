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
- Multi-currency conversion and organization-specific tax/accounting policy mapping.
- Full receivables-based credit exposure including posted invoices, payments, returns and checks.
- Quote/proforma documents and credit notes; the initial sequential invoice engine is delivered in increment 0012.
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


## Sequential sales invoicing — Migration 0012

The first invoice issuance service is implemented in `issue_sales_invoice(...)` and `get_sales_invoice(...)`.

- An invoice can only be issued from a confirmed, processing, partially delivered or delivered order.
- One sales order can have at most one invoice in this increment.
- Numbering is organization- and branch-scoped, sequential per Gregorian calendar year, with the organization row locked while allocating the sequence. Format: `ORGCODE-INV-YYYY-000001`.
- Invoice header stores a customer-name snapshot; invoice lines preserve quantity, unit price, description and line totals at issue time.
- Discount is a fixed amount; tax is calculated in basis points on subtotal after discount; freight is added after tax.
- Salesperson commission is calculated on the discounted taxable base and stored separately; it is not added to the customer's invoice total.
- Issuance, sequence increment, line snapshots and audit event are one database transaction. The invoice is not silently overwritten or deleted.

The tax rate is an explicit input, not an assertion of the legally applicable tax rate. Tax policy, invoice printing templates, official e-invoice submission, payment allocation, receivable journal posting, credit notes and multiple invoices per order remain subsequent work. Commission is calculated and recorded, but payroll/payable settlement is not yet posted.


## Sales invoice accounting — Migration 0013

Invoice accounting is configured per organization through `configure_sales_invoice_accounting(...)`; no universal chart-of-accounts codes are assumed. The mapping identifies receivables and sales revenue, with optional tax payable, freight revenue, commission expense and commission payable accounts.

`post_sales_invoice_journal(...)` validates organization ownership, account activity and currency, builds a balanced journal, validates the debit/credit equality, posts it and links it to the invoice in one transaction. The invoice lock and unique journal link make repeated posting calls idempotent. Tax and freight accounts are mandatory only when those invoice amounts are non-zero; both commission accounts are required when commission is present.

This increment posts invoice receivable/revenue and the separately calculated commission accrual. It does not yet allocate customer receipts or checks against invoices, post receipt settlements, create credit notes, or calculate aged receivables. Those are required before credit exposure can be treated as a full accounts-receivable balance.


## Customer cash/bank receipts and invoice settlement — Migration 0014

- Customer receipts have independent sequential receipt numbers and can remain unapplied until the operator selects the correct invoice(s).
- A receipt can be allocated partially or across multiple invoices; allocations cannot exceed the receipt's remaining amount or the invoice's outstanding balance.
- Receipt and invoice must belong to the same organization and customer and use the same currency.
- An invoice must first have a posted receivable journal. Each allocation then posts a balanced settlement journal: debit the configured cash/bank account and credit that same accounts-receivable ledger. The journal, allocation, receipt balance and invoice status update commit atomically.
- Invoice status becomes `partially_paid` or `paid`; customer credit exposure now includes outstanding issued invoices and excludes already invoiced orders to avoid double counting.
- Cash and bank accounts are organization-specific settings on the sales invoice accounting rule; no account codes are hard-coded.

This increment covers cash and bank transfers. Received checks are deliberately not treated as cash receipts merely because they are held or allocated in treasury; check settlement must be tied to the bank-cleared event. Receipt refunds, reversals, bank statement matching automation and receipt allocation to customer advances remain subsequent work.


## Receivables due dates and aging — Migration 0015

Invoices now snapshot a due date from the customer's payment terms when issued. `get_customer_receivables_report(...)` returns invoice-level open balances and currency-separated totals in five aging groups: not due, 1–30, 31–60, 61–90 and over 90 days. Partial customer receipts reduce the invoice balance and aging totals; fully paid invoices are excluded. An explicit `as_of` date can be supplied for reproducible reports and tests.

Aging is based on calendar dates and the invoice due date. Disputed balances, promises to pay, expected check collection and foreign-exchange revaluation are not yet modeled in this report.


## Sales returns, quality inspection and credit notes — Migration 0016

- A return is opened against a specific issued invoice and invoice line; cumulative returned quantity cannot exceed the originally invoiced quantity.
- Returned fabric/rolls are received as distinct inventory lots with `inspection_hold` quality status. They are not available for sale or reservation while inspection is pending.
- Inspection has three explicit outcomes: `restock` (release the lot to available stock), `quarantine` (accept the commercial return but keep stock blocked), or `reject` (record the goods leaving the business and issue no credit note).
- Accepted returns issue a credit note with a balanced journal: debit sales revenue/returns and, where applicable, debit tax payable; credit accounts receivable.
- Discount and tax are prorated cumulatively across partial returns to reduce rounding drift. Freight is not automatically credited in this increment.
- Accepted credit notes reduce invoice outstanding balances, receivables aging and customer credit exposure. Rejected and inspection-pending returns do not reduce receivables.
- Return receipt, inventory movement, inspection decision, credit note, journal and audit events are transactionally recorded at their respective stages.

Sales commission reversal, freight refunds, credit balances/refunds where the original invoice was already paid, supplier recovery for defects and image/evidence attachments are still to be integrated. This increment is a controlled foundation for uncut-roll returns; the business inspection policy and authorized role checks must be enforced by the API/application layer.
