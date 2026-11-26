# SANA Supplier Payables Engine — increment 0018

## Scope delivered
- Organization-level supplier accounting rule: accounts-payable, purchase/expense, optional recoverable-tax, cash and bank accounts.
- Supplier bills with supplier invoice number, invoice date, due date, currency, lines, tax and total.
- Optional purchase-order matching. When matched, each bill line must reference a line in that order and cumulative billed quantity cannot exceed cumulative physical received quantity.
- Bill posting creates a balanced journal: debit purchase/expense (and tax receivable when applicable), credit accounts payable.
- Supplier settlements support cash and bank transfer, allocate payment across one or more posted bills, prevent allocation beyond each bill's remaining balance and post Dr AP / Cr cash or bank.\n- Outgoing checks can be linked to supplier bills while still prepared. The payment remains `pending_clear` and does not reduce AP aging until the treasury lifecycle reaches bank-cleared status; only then does it post Dr AP / Cr bank. Bounced, voided or stopped linked checks cancel the pending reservation without posting settlement.
- Bills move through draft, posted, partially_paid and paid states.
- Supplier AP aging is grouped by supplier/currency and current, 1–30, 31–60, 61–90 and over-90-day buckets.

## Service entry points
- `configure_supplier_accounting_rule(...)`
- `create_supplier_bill(...)`
- `post_supplier_bill(...)`
- `pay_supplier_bills(...)`
- `get_supplier_payables_report(...)`

## Important controls
- No hard-coded ledger account IDs; every account mapping is organization-scoped, active and currency-checked.
- No payable is recognized when a purchase order is created or goods physically arrive. Liability is recognized only when a supplier bill is posted.
- Purchase-order bill quantities are matched against actual received quantities, not merely ordered quantities.
- Payment allocations are separately recorded and immutable in normal workflow; payment cannot exceed a bill's open balance.
- Journal entries are linked back to the bill/payment for traceability and audit events are written.

## Not yet delivered
- Reversal after a check has cleared, partial check settlement, and replacement-check workflows. Current check settlement requires exact allocation equal to check amount and settles only on bank clearance.
- Payment cancellation/reversal, supplier advance balances, withholding tax, landed cost and FX revaluation.
- Inventory-vs-expense account selection by stock category; current bill posting uses the configured purchase/expense account.
- Full role/permission enforcement at API boundary.

This increment is a tested foundation, not a commercial-ready AP module.

## Supplier credit notes — increment 0020

- Draft supplier credit notes reference one posted/partially settled supplier bill and record the credit subtotal plus any recoverable-tax reversal.
- Posting creates a balanced journal: debit accounts payable; credit purchase expense and, when present, recoverable purchase tax.
- Credit notes reduce supplier AP aging and the amount available for future cash, bank or outgoing-check settlement.
- The combined posted payments, pending outgoing-check reservations and posted credit notes may never exceed the original bill total. A credit note is revalidated at posting time so it cannot consume a balance already reserved by a pending check.
- Posting is idempotent; a posted note returns its existing journal entry rather than posting twice.
- Automated tests cover partial settlement plus credit, balanced journal posting, AP aging, over-credit prevention and pending-check reservation protection.

Service entry points:
- `create_supplier_credit_note(...)`
- `post_supplier_credit_note(...)`

This increment handles financial supplier credits. Physical return-to-supplier movements and lot/roll traceability are delivered separately in the Purchasing Engine; replacement deliveries, supplier claim evidence and invoice price/quantity variance workflows remain future work.

- A financial credit note may optionally reference one posted physical supplier return. The link is unique, organization- and supplier-scoped, and cannot point to a draft return.
- Strong traceability is enforced at both credit-note creation and posting: the bill must reference a purchase order, and every returned lot must trace through its receipt line to a purchase-order line actually included on that bill. Returns from another order, an unbilled line, a different supplier, an uninspected receipt, or an orphan return record cannot reduce the bill.
- The credit-note goods subtotal is capped at the value of returned quantities priced at the matched supplier-bill line's unit price. Returned quantities cannot exceed the quantity billed on that line, and duplicate purchase-order lines on one bill are rejected. Tax reversal remains separately stated.
- The physical-return posting and financial credit-note posting remain separate controlled documents: stock leaves on the return posting; AP changes only when the matching supplier credit note is posted.


## Subcontractor service invoices

A supplier-bill line may now reference one exact production subcontractor dispatch. The dispatch and supplier account must belong to the same organization, the supplier's person must be the named subcontractor, and currencies must match. A dispatch can be linked to only one supplier-bill line. The actual invoice amount is entered on the bill line and may differ from the dispatch's recorded service-charge estimate. The bill remains draft until explicitly posted; posting uses the organization's configured supplier accounting mappings and creates the normal payable journal entry. This does not yet capitalize the charge into inventory/WIP valuation.


## Optional production WIP capitalization

Organizations may configure an optional production WIP asset ledger account in the supplier accounting rule. When enabled, posting a supplier bill moves the value of lines linked to production subcontractor dispatches to this WIP asset account; all other supplier-bill lines continue to debit the configured purchase-expense account. Accounts payable remains credited for the full invoice total, and tax is handled by the existing tax-receivable mapping. The WIP account must be a separate active asset account in the organization's bill currency. If no WIP account is configured, existing expense posting behavior is unchanged.


When the optional production WIP asset account is configured, only invoice lines linked to a subcontractor dispatch are debited to that asset account. Other lines on the same mixed invoice remain debited to purchase expense. If no WIP account is configured, all lines retain the existing purchase-expense treatment. The WIP account must be an active asset account in the same organization and currency, distinct from AP and purchase expense.
