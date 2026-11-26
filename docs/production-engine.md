# SANA Production Engine — increment 0005

## Delivered domain foundation

- Organization-scoped production orders linked optionally to a confirmed sales workflow.
- Configurable ordered production operations.
- Internal or outsourced operations with a named processor/subcontractor.
- Material requirement records linked to stock items.
- FIFO reservation of quality-approved inventory lots against production material requirements.
- Atomic issue of reserved materials into production, with source-lot movements and issued-quantity reconciliation.
- The first production operation is blocked until all planned material requirements have been issued.
- Sequential operation release and execution controls.
- Per-operation input, output and waste quantities.
- Final-stage output receipt creates a new inventory lot and stock movement.
- Production output is received in a pending-inspection quality state and is not immediately available for sale.

## Service entry points

- `reserve_production_materials(...)` allocates FIFO lots and reserves all remaining material requirements atomically.
- `issue_production_materials(...)` consumes the reserved lots, creates issue movements and updates issued quantities.
- `start_production_operation(...)` blocks the first operation until planned materials are issued.

## Invariants

- Production output item and material items must belong to the same organization.
- A production order cannot be released without operations.
- Operation sequence numbers must be continuous from 1.
- An outsourced operation must identify its processor.
- An operation cannot start before its preceding operation is complete.
- Output plus waste cannot exceed the operation input.
- Operation input cannot exceed the previous stage's output (or planned quantity at stage one).
- Final operation requires an active output location and unique lot code.
- Final production receipt, inventory lot, movement and audit event are committed atomically.

## Not yet delivered

- Work-in-progress stock tracking and inter-stage locations.
- Subcontractor dispatch, custody, service charges, delivery and reconciliation.
- Partial batch processing and multiple output lots per operation.
- Quality inspection, defect disposition, rework and scrap workflows.
- Cost roll-up, labor, overhead and production variance accounting.
- End-to-end production tests against PostgreSQL.

This is the initial production domain/service layer, not yet connected to live UI or operationally approved.

## Outsourced processing custody — increment 0006

- Each dispatch is linked to the exact production order, outsourced operation, named subcontractor and source inventory lot.
- Dispatch requires an active stock location configured as a subcontractor custody location. Quantity is moved out of the internal source lot into a dedicated custody lot at that location.
- Partial returns are supported. Returned quantity creates a new lot at an internal location with pending-inspection status; it is not immediately sellable.
- Process loss or shortage is recorded separately from good returned quantity. Return plus loss cannot exceed the quantity still in custody.
- Dispatch service charge and currency are recorded for later costing/accounting integration; no payable or journal entry is posted yet.
- Open custody can be reported by subcontractor. An outsourced operation cannot be completed while any dispatch remains unreconciled.
- This increment establishes lot-level physical custody and quantity reconciliation. Supplier invoices/payables, quality disposition, multiple outputs and live management UI remain separate work.


## Production WIP lineage — increment 0007

- Any non-final operation can now record its output as a dedicated work_in_progress inventory lot and operation output receipt.
- The next internal operation must identify the exact WIP lot produced by the immediately preceding operation; quantity is deducted and a production WIP issue movement is recorded.
- A later outsourced operation must dispatch only a WIP lot produced by the immediately preceding operation. First-stage outsourcing may still dispatch issued raw-material stock.
- Subcontractor returns enter internal stock as work_in_progress, never as sellable inventory. Completion of that outsourced stage consumes the returned WIP lots and produces the next stage's output.
- Final-stage output remains pending_inspection; it becomes sellable only through a separate quality-release workflow.
- Legacy single-stage completion remains compatible. To enable traceability across multiple stages, record an output location and lot code at every intermediate operation.


## Subcontracting cost visibility — increment 0008

- A cost review report now lists every subcontractor dispatch, including reconciled dispatches, with the recorded service charge, currency, good returned quantity, loss and remaining custody balance.
- The report provides an indicative service charge per good returned unit when a positive returned quantity exists; the value is expressed in the currency's minor units.
- The report distinguishes dispatches with no invoice, draft supplier invoices and posted payables. A dispatch estimate/charge is not automatically treated as a payable; actual subcontractor invoices must be entered and explicitly posted through the supplier-payables workflow.
- Material, labor, overhead and full production cost roll-up remain separate work.


## Subcontractor service invoice reconciliation — increment 0009

- Supplier invoice lines can link to one exact production subcontractor dispatch.
- Organization, named subcontractor/supplier identity and currency are validated; a dispatch cannot be billed twice.
- Actual invoiced amount is entered separately from the dispatch's recorded service-charge estimate.
- The invoice follows the existing draft-to-posted supplier-payables workflow and creates the normal AP journal entry on posting.
- If no production WIP asset account is configured, the linked invoice line follows the normal purchase-expense mapping. When the optional WIP account is configured, see increment 0010 below for WIP capitalization.


The subcontracting cost report also resolves the linked supplier-bill line and displays the actual invoiced amount, invoice number/status and variance against the dispatch estimate. Only a non-cancelled supplier bill is treated as an active invoice match; a draft invoice is shown as draft and is not represented as a posted payable.


## Subcontractor service cost capitalization — increment 0010

- An optional organization-level production WIP asset account can be configured in supplier accounting mappings.
- When a supplier bill is posted, the actual amount on each dispatch-linked line is debited to the WIP asset account; ordinary bill lines remain debited to purchase expense.
- The supplier payable is credited for the full bill total and tax treatment remains unchanged.
- This creates the accounting-side WIP cost entry and preserves the dispatch-to-production-order reference through the bill line.
- It is not yet a full per-roll valuation or finished-goods cost transfer: material costs, labor/overhead allocation, WIP-to-finished-goods release and production variance settlement remain future work.


## Production-order subcontracting cost summary — increment 0010

A grouped report now aggregates subcontractor dispatches by production order and currency. It separates recorded service-charge estimates, actual invoiced amounts, posted invoice amounts and draft invoice amounts, and shows estimate-to-invoice variance, unbilled dispatch count, process loss and quantity still held in subcontractor custody. Different currencies are never added together. This is a subcontracting-cost view, not yet a complete production-cost valuation: raw-material cost allocation, internal labor/overhead, WIP-to-finished-goods capitalization and per-lot cost roll-forward remain separate work.


## Production order and roll actual-cost visibility — increment 0011

- `get_production_order_actual_cost_report(...)` builds a currency-separated actual-cost view for one production order and its final output rolls.
- Raw-material cost is derived from actual `production_issue` movements, traced back to the exact inventory lot and purchase receipt line unit cost. Missing purchase-cost lineage is explicitly flagged rather than guessed.
- Subcontractor costs are recognized as actual only when the linked supplier bill is posted. Draft bill amounts and dispatch estimates remain separately visible and are not silently promoted to actual cost.
- Final output lots receive a proportional cost view based on their output quantity. Different currencies are never added together.
- The report includes operation waste quantities, raw-material lot-level cost details, final roll identity, quantity and quality state.
- This increment is intentionally report-only. It does not yet create a WIP-to-finished-goods journal entry or permanently capitalize per-roll values. Production WIP transfer, finished-goods inventory account mapping, waste-cost treatment policy, and auditable cost-allocation postings remain the next implementation increment.
- Important costing boundary: costs without traceable receipt-line purchase cost are marked incomplete. No default currency, estimated material price, or draft subcontractor invoice is treated as a posted actual.


## Production output accounting mappings — increment 0012

- Supplier accounting configuration now supports separate organization-scoped mappings for finished-goods inventory (asset) and production waste expense (expense), alongside the existing production WIP asset account.
- Configuration validates organization, active status, shared currency, account types, and prevents WIP and finished-goods inventory from being the same account.
- These mappings prepare the ledger boundary for auditable WIP-to-finished-goods capitalization and explicit waste disposition. They do not by themselves post a cost transfer; actual transfer remains blocked until source costs, roll allocations and waste policy can be reconciled without double counting.


## Production WIP capitalization — increment 0013

- `post_production_wip_to_finished_goods(...)` creates a posted, balanced journal entry that debits finished-goods inventory and credits production WIP.
- This first safe posting scope is intentionally limited to subcontractor service invoice lines that were already posted to the configured WIP asset account. Draft invoices, dispatch estimates, raw-material analytical costs, internal labor and overhead are not capitalized.
- Only accepted final output rolls participate. Pending-inspection, quarantined, rejected and intermediate WIP receipts are excluded.
- Cost is allocated by accepted roll quantity using a largest-remainder method, so roll-level debit amounts add up exactly to the WIP credit in minor currency units.
- Posting is separated by currency and idempotent for each production order/currency pair. The journal source and audit event retain the roll allocation detail.
- This does not yet complete full production costing. Raw-material receipt/issue accounting, internal labor, overhead and explicit waste-cost treatment must be delivered before the report's full production cost can be transferred.


### Exact roll-level cost allocation and waste treatment — increment 0014

- The analytical production cost report now allocates known costs to accepted final rolls using integer minor currency units and a largest-remainder distribution.
- For each currency, the sum of roll allocations exactly equals the order-level known actual cost; per-roll rounding can no longer create or destroy a minor unit.
- The current analytical policy treats recorded process waste as absorbed by accepted output: all traceable material and posted subcontractor costs are divided over accepted final quantity. Waste quantity remains separately visible in the report.
- Nonaccepted and intermediate receipts remain outside the saleable-output denominator and receive no finished-roll allocation.
- This is an analytical allocation policy only. It does not post a waste expense journal or capitalize raw-material cost; those require inventory acquisition and issue accounting to be in place first.


## Raw-material perpetual inventory and production issue accounting — increment 0015

- Added an optional organization-level raw-material inventory asset mapping alongside the production WIP asset mapping.
- When enabled, a supplier bill line matched to a purchase-order goods line is debited to raw-material inventory, not purchase expense. The line is capitalized only when its unit price matches the PO valuation and sufficient quality-accepted, inspection-completed receipt quantity exists beyond already posted invoices.
- Supplier invoice price variances are not silently capitalized; they must be handled through a separately designed purchase-price-variance workflow.
- During production issue, each consumed lot is traced back to its accepted purchase receipt and PO line. The issue is blocked unless posted supplier invoices cover the cumulative quantity consumed from that PO line.
- The issue journal debits production WIP and credits raw-material inventory using the receipt's traceable unit cost. Physical issue movements, journal posting and audit details commit atomically.
- This capability is opt-in: organizations without the raw-material inventory mapping retain the existing physical-only issue workflow. To enable accounting, configure raw-material inventory and production WIP as distinct active asset accounts in the same currency.
- Current limitations: one mapped currency per organization accounting rule; supplier price variances, freight/landed-cost allocation, returns after capitalization, and multi-currency production costing require subsequent dedicated workflows.


## Purchase price variance accounting — increment 0016

- Supplier invoice goods lines continue to capitalize inventory at the purchase-order valuation, preserving the receipt lot's traceable unit cost used by production issue accounting.
- The difference between the actual supplier invoice line total and the PO-based inventory valuation is posted separately to an optional purchase price variance expense account.
- An unfavorable variance debits the variance account; a favorable variance credits it. The supplier payable remains the full actual invoice amount.
- A variance account is mandatory only when a variance exists and raw-material inventory capitalization is enabled. This prevents silently hiding supplier price differences in stock value or ordinary purchase expense.
- Quantity eligibility remains limited to quality-accepted receipt quantities not already covered by posted supplier invoices. Tax remains separately mapped.
- This increment handles purchase price differences only. Freight, insurance, customs and other landed costs require a separate allocation workflow across accepted receipt lots and must be carried into later material issue valuations before being treated as fully capitalized.


## Freight, insurance and customs landed-cost capitalization — increment 0017

- `allocate_purchase_landed_cost(...)` records a separately referenced freight, insurance, customs or similar landed-cost charge against one fully inspected purchase receipt.
- The charge is allocated across quality-accepted receipt lines in proportion to accepted quantity. Integer minor currency units are distributed with a deterministic largest-remainder rule, so allocations sum exactly to the entered charge.
- The accounting entry debits raw-material inventory and credits purchase expense, reclassifying the already-recognized landed-cost charge rather than creating a second payable or duplicating the supplier invoice.
- The allocated amount per accepted unit is stored at six decimal places on the receipt line. Production material issue valuation adds this rate to the PO-based material unit cost, so landed costs flow into WIP and downstream production costing.
- Allocation is blocked if any lot from the receipt has already been issued to production; this prevents retroactive valuation changes to material already consumed.
- The service requires an active raw-material inventory asset and purchase-expense account in the same currency. It is idempotent by organization/reference.
- Current scope allocates by accepted quantity. Value/weight/volume-based allocation, multiple-currency freight, landed-cost invoice/payable capture, post-issue cost adjustments and return-related landed-cost reversals remain future work.


## Landed-cost reversal on supplier returns — increment 0018

- Posting a physical supplier return now resolves each returned lot to its exact inspected purchase-receipt line and supplier purchase order.
- If the returned receipt line carries capitalized freight, insurance, customs or other landed cost, the proportional amount for the returned quantity is reversed from inventory.
- The reversal journal debits purchase expense and credits raw-material inventory. It does not create or duplicate an accounts-payable credit; the supplier credit-note workflow remains the separate financial settlement.
- The return posting, stock movement, reversal journal and audit details are atomic. The return stores the reversal journal reference for traceability.
- Returns containing landed costs in more than one currency are blocked rather than netted together. The accounting mapping must have active raw-material inventory and purchase-expense accounts in the receipt currency.
- The reversal is limited to the physical quantity actually returned and available for return. Base purchase cost and supplier payable reduction continue to be handled by the supplier credit-note process.


## Production waste disposition and recoverable scrap — increment 0019

- `record_production_waste_disposition(...)` classifies measured waste from a completed operation as `recoverable` or `nonrecoverable`.
- The sum of all classified quantities is locked against the operation's recorded waste quantity and cannot exceed it. Unique references prevent duplicate disposition records.
- Recoverable offcuts or scrap create a distinct inventory lot under a designated scrap stock item and internal location. The scrap lot starts in `pending_inspection` quality status and is not available for sale or production until inspected.
- `inspect_recovered_scrap_lot(...)` supports accepted, quarantined and rejected outcomes. Accepted scrap becomes available inventory; quarantined and rejected material remain unavailable.
- Nonrecoverable waste is recorded as a measured loss and does not increase inventory.
- The production actual-cost report now separates recoverable, nonrecoverable and unclassified waste quantities, while preserving the total measured operation waste.
- This increment establishes quantity disposition and inventory traceability. Monetary scrap valuation, waste-expense journal allocation and recovered-scrap cost-layer valuation remain separate accounting work; the system does not invent a scrap value.


## Waste valuation and accounting — increment 0020

- Supplier accounting configuration now supports a dedicated recoverable-waste inventory asset account, in addition to the existing production waste expense account and WIP asset account.
- `post_production_waste_accounting(...)` posts an explicitly reviewed monetary value for a single waste disposition. It never derives a scrap price from quantity or silently estimates a cost.
- Recoverable waste: debit recoverable-waste inventory asset; credit production WIP.
- Nonrecoverable waste: debit production waste expense; credit production WIP.
- Both journal lines use the same configured currency; the WIP and destination accounts must be active, distinct, organization-scoped, and of the correct account types.
- The posting is atomic, audited, and idempotent. A disposition can have only one accounting journal entry. The reviewed amount and currency are retained on the disposition record.
- The value must be established by the business's documented costing review before posting. This service does not yet automatically derive operation-level waste cost from exact material-consumption and process-cost layers; this avoids assigning invented or misleading values. Full automatic cost-layer allocation and reversals for scrap sale/consumption remain future work.


## Recovered scrap reuse as production input — increment 0021

- Quality-accepted recovered scrap lots can now be reserved through the normal FIFO production-material reservation workflow when a new production requirement references the scrap stock item.
- Before issue, the recovered lot must be linked to a recoverable waste disposition that has a posted valuation journal and a recorded currency. Unvalued, uninspected, quarantined or rejected recovered scrap is blocked from production consumption.
- The issue service recognizes recovered-scrap provenance separately from purchased receipt lots. It does not incorrectly require a supplier purchase order, receipt valuation or posted supplier invoice for recovered material.
- On issue, the new production order is debited to WIP and the dedicated recoverable-waste inventory asset is credited. Purchased inputs in the same issue continue to credit the raw-material inventory asset; mixed issues produce one balanced journal with separate credit lines by source inventory account.
- Partial issues allocate the recovered lot's carrying amount cumulatively using integer minor currency units. The final issue relieves the remaining carrying value exactly, preventing rounding drift or value above the original scrap capitalization.
- Physical quantity movement, reservation fulfillment, production requirement issued quantity, journal and audit allocation are committed atomically. The audit record retains the recovered lot and original waste disposition references.
- Currency must match the configured WIP and recovered-scrap asset accounts. If the required mapping or source valuation is missing, the material issue is rejected rather than silently expensed or assigned an estimated value.
- This increment completes the production-reuse route. Sale of recovered scrap through the standard sales order, delivery, invoice and cost-of-goods-sold workflow, plus controlled non-sale stock write-off, remain subsequent integrations.


## Recovered scrap sale and controlled non-sale exits — increment 0022

- Recovered scrap is sold through the existing sales engine: create a normal sales order, add the recovered-scrap stock item, reserve its quality-accepted lot, issue the customer invoice and post the normal receivable/revenue journal.
- A separate cost-of-sales posting then relieves the scrap inventory asset and debits the configured recovered-scrap COGS expense account. This separation prevents duplicate revenue and keeps invoice revenue, tax and receivable logic in the standard sales module.
- The cost-of-sales service accepts only invoices whose stock reservations resolve entirely to quality-accepted, valued recovered-scrap lots. It requires the invoice's standard accounting journal to be posted first and requires matching invoice/scrap valuation currency.
- Dispatch consumes the reserved quantities, fulfills reservations, posts append-only inventory movements and records each lot's quantity and carrying-value exit against the invoice and COGS journal. Repeated posting is idempotent.
- Carrying value is relieved cumulatively in integer minor units across partial exits, so the final exit reconciles exactly to the original recovered-scrap capitalization.
- Non-sale exits support controlled internal use, disposal and donation. They require a unique reference and reason, consume only unreserved available quantity, debit the configured stock-exit/waste expense and credit recovered-scrap inventory, and create an auditable stock-exit record.
- The recovered_scrap_stock_exits ledger is the common traceability layer for sold and non-sale exits. It links the original waste disposition, recovered lot, quantity, currency, carrying value and accounting journal.
- Configure SalesInvoiceAccountingRule.recovered_scrap_cogs_expense_account_id as an expense account in the invoice currency. Configure SupplierAccountingRule.recoverable_waste_inventory_account_id as the scrap asset and production_waste_expense_account_id as the non-sale exit expense.
- These services deliberately do not silently create a sales order or invoice: commercial pricing, customer credit approval, tax, freight and receivable terms remain governed by the existing sales workflow.


## Production waste lifecycle management report — increment 0023

Service: `get_production_waste_lifecycle_report(organization_id, production_order_id=None)` in `sana_core.recovered_scrap`.

The report returns an operation-by-operation view of measured waste and every recorded disposition. For each production operation it shows measured waste, classified quantity and the still-unclassified balance. Each disposition includes its reference, classification, reason, original quantity, valuation status and journal link.

For recoverable scrap, the report adds the recovered stock item, lot code, quality status, on-hand, reserved and available quantities. It follows all downstream exits:
- **Production reuse:** derived from `production_issue` inventory movements and their material-requirement / consuming production-order links.
- **Sale:** linked to the normal sales invoice, the scrap COGS journal and the stock-exit record.
- **Other exits:** internal use, disposal and donation, with their reason and journal link.
- **Remaining stock:** current physical balance and remaining carrying value.

All carrying-value allocations use cumulative integer minor-unit rounding across the chronological sequence of production reuse, sales and other exits. The final remaining value reconciles to the explicitly capitalized original value. Quantities are shown in the source production order's base unit. Monetary summaries are grouped by currency and never combined across currencies. Unvalued waste remains unvalued in the report; the service does not infer a price or create accounting entries.

The report can be scoped to one production order or an entire organization. It is read-only and does not post movements or journals. The output is structured for later use by the management dashboard, downloadable reports and the SANA analytics engine.


## Shared management reporting engine and exports — increment 0024

The first reusable reporting adapter is now registered in `sana_core/reporting.py`. It separates report execution from presentation/export and is designed to accept further engine reports without creating report-specific export code.

Registered report:
- Code: `production_waste_lifecycle`
- Runner: `run_report(organization_id=..., report_code=..., filters={...})`
- Optional filter: `production_order_id`
- Export adapters: `export_report_xlsx(report)` and `export_report_pdf(report)`, both return bytes for an API response, download endpoint or background job.

Excel contains four sheets: Summary, Operations, Dispositions and Events. It preserves traceability references, invoice and journal IDs, quality status, quantities, currency and carrying values. The PDF is a landscape management summary with operation/disposition details.

The registry rejects unknown report codes and filters. All report data remains organization-scoped by the underlying query service. Monetary amounts are exported in integer minor units, separated by currency; exports do not calculate exchange rates or invent missing valuations.

PDF supports Latin text by default. For Persian/Arabic output, configure `SANA_REPORT_PDF_FONT` to a Unicode TTF font available on the deployment host. Arabic shaping and bidirectional layout are enabled through the reporting dependencies. The service raises a clear configuration error instead of silently generating unreadable Persian glyphs when no Unicode font is configured.

Dependencies added: openpyxl, reportlab, arabic-reshaper and python-bidi. Automated tests cover workbook sheet structure and traceability, PDF validity, report/filter validation and missing Persian font configuration.


## Management reports dashboard integration — increment 0025

A framework-neutral Persian management screen and response adapter are now available in `sana_core/reporting_web.py`.

- `render_reports_dashboard(...)` renders a responsive RTL dashboard with report selector, optional production-order filter, KPI cards, disposition detail table and Excel/PDF download links.
- `reporting_response(...)` is the authenticated host-application adapter. The host must resolve the current user and active organization from its trusted persistent session, then pass those identifiers to this adapter. Organization scope is never accepted from the browser.
- Viewing requires `reports.view`; downloading requires both `reports.view` and `reports.export`.
- Migration `0038_reporting_permissions` registers these permission codes for the SANA role/permission manager. The organization owner should grant them to the appropriate manager roles; export can be granted separately from viewing.
- Export responses include the correct MIME type and attachment filename. Invalid report/filter/format requests return a controlled 400; unauthenticated and unauthorized requests return 401/403.

The legacy Matin prototype in `app.py` and `gateway.py` uses a separate SQLite database and in-memory sessions. It is intentionally not wired to this SQLAlchemy reporting service: doing so would mix unrelated data stores and bypass SANA's organization-scoped membership and permission checks. The host SANA management application should mount these adapter responses under `/manage/reports` and `/manage/reports/export/{xlsx|pdf}` after its persistent-session middleware is in place. This module is the reusable screen/controller integration layer, not a claim that the old Matin demo server has become the production SANA admin host.

Tests cover RTL rendering, responsive filters, safe HTML escaping, trusted organization scope, view denial, separate export authorization and Excel response headers.


## Mountable SANA management reports application — increment 0026

A WSGI mount point is now provided in `sana_core/reporting_wsgi.py`.

### Routes
- `GET /manage/reports` — Persian RTL reports dashboard.
- `GET /manage/reports/export/xlsx?report_code=...` — Excel attachment.
- `GET /manage/reports/export/pdf?report_code=...` — PDF attachment.
- The optional `production_order_id` filter is passed to the selected report generator.

### Authentication and organization context
The WSGI adapter accepts trusted upstream environ values `sana.user_id` and `sana.organization_id`. If these are not supplied, it resolves the persistent SANA session cookie and infers the organization only when the user has exactly one active organization membership. For multi-organization users, the authenticated host must supply the active organization context; a browser query parameter is never used to select or override the organization.

Every request is still checked against SANA's `reports.view` permission, and file downloads additionally require `reports.export`. Unknown routes and non-GET requests are rejected. Responses set no-store, nosniff and a restrictive content security policy. The adapter does not create its own login/session system and does not use the legacy prototype's SQLite or in-memory sessions.

### Mount example
A WSGI host can mount the callable under the `/` prefix using its normal dispatcher, or route the three paths above directly to `create_reports_wsgi_app()`. The host authentication middleware should populate the two trusted environ values after validating its own persistent session and active organization membership. The SANA session cookie path can be used for a standalone single-organization deployment.

### Generic engine report registration
Any engine can register a report at application startup with `register_report(code=..., title=..., description=..., filters={...}, generator=...)` in `sana_core.reporting`. The generator receives the trusted `organization_id` plus only its declared filter keywords. The same dashboard catalogue, permission checks, Excel export and PDF export then work without report-specific web code. Duplicate report codes and invalid filter declarations are rejected.

The host application's existing `app.py`/ `gateway.py` files remain the earlier Matin demo prototype, not the SANA persistent-session host. This WSGI adapter is a deployable integration boundary, but it is not represented as a complete login-enabled management application until a production host mounts it and provides trusted user/organization context.


## Central Event & Activity Management Engine — increment 0027

SANA now has a first implementation of a central, organization-scoped activity event stream. The existing `audit_events` table from the identity foundation is expanded rather than replaced, preserving earlier audit records.

### Purpose and scope
The event stream is designed to answer: who or what performed an action, when it happened, in which organization and branch, what object it concerned, through which channel, and whether it succeeded, failed, was denied or partially completed.

Supported actor classes include owner, manager, employee, customer, supplier, sales representative, system, AI agent (including Sojan), API client and external integration. Event categories are extensible and can include authentication/security, customer, sales, orders, inventory, purchasing, production, finance, reporting, administration, integrations and AI actions.

### Event envelope
Each event can carry:
- timestamp, event code, category, severity and outcome;
- organization and optional branch scope;
- actor type, user identity and a safe display label;
- affected entity type and identifier;
- source channel, request ID and correlation ID;
- bounded duration, IP address and user-agent metadata;
- structured details, with common credential/payment-secret keys redacted before persistence.

The event writer is `sana_core/events.py:record_event`. It is append-only at the service layer, and migration 0039 also installs a PostgreSQL trigger that rejects UPDATE and DELETE against existing audit events. A correction or reversal must be represented by a new event, never by rewriting history.

### Management event history
The authenticated route `GET /manage/events` is mounted in the WSGI management adapter. It requires `events.view` and provides a Persian RTL search page with filters for date/time range, event code, category, actor type, outcome, entity type/ID and safe text search. Results are organization-scoped, newest-first and paginated (up to 200 per page). The search service is `sana_core/events.py:search_events`.

Migration `0039_activity_event_stream` adds the event metadata columns and indexes and registers `events.view` and `events.export` permissions. Viewing and export are separate permissions; export is reserved for a subsequent controlled CSV/Excel export route. Appropriate manager roles must be granted these permissions through SANA's role-permission manager.

### Critical design distinction: audit trail vs. domain event bus
The audit stream records the human/system/AI activity and its outcome. It is not by itself the workflow event bus. SANA's next event-architecture increment will add transactional domain-event publication (outbox pattern) for events such as `SalesOrderConfirmed`, `InventoryReserved`, `CheckReceived`, `ProductionOperationCompleted` and `InvoiceIssued`. That second stream will safely trigger notifications, Sojan proactive guidance, automation rules, integrations and background work without losing events if a worker or external service is temporarily unavailable.

### Sojan Smart Assistant event policy
Sojan's consequential actions must be recorded with actor type `ai_agent`, source `ai`, an action/event code, relevant entity identifiers, authorization/approval reference where applicable, outcome, and correlation ID. Do not store full prompts, private conversation text, passwords, session tokens, bank/card secrets or unnecessary personal data in the audit details. Log a concise action summary and the minimum evidence needed for accountability. Read-only answers may be sampled/configured separately; mutations, approvals, exports, tool calls and denied actions should be recorded.

### Coverage and rollout
The event writer and search page are now implemented, but this does not mean every existing business service is already instrumented. Each engine must emit events at its transaction boundary, and the host authentication middleware must emit successful/failed login, logout, session expiry and access-denied events. For business mutations, write the event in the same database transaction as the underlying change where practical; for asynchronous side effects, publish through the planned transactional outbox. Event coverage will be expanded engine-by-engine and verified with tests.

The event table is organization-scoped. Cross-organization platform operations require a separate platform-operator audit scope and must never be exposed through an ordinary organization manager's event search.


Authentication hooks now emit `auth.login.success` when a persistent session is created and `auth.logout` when it is revoked. The host should pass the resolved organization and actor type to `create_session(..., organization_id=..., actor_type=...)`, and pass the active organization to `revoke_session(...)`. Failed login attempts and expired sessions must be emitted by the host authentication middleware because they occur before or outside successful session creation.
