# SANA Supplier Claims & Recovery Engine

## Purpose

A supplier claim is the controlled case file for a shortage, quality defect, delivery damage, price discrepancy or missing supplier document. It preserves the investigation and supplier response without silently changing stock or accounts payable.

The claim is linked to one purchase order and may additionally reference the exact goods receipt, physical supplier return and supplier bill. Source-document checks enforce the same organization and supplier; receipt, bill and return links must trace to the selected purchase order.

## Lifecycle

1. **Open** — record the issue, supplier, purchase order, reported date, claim category and requested recovery amount.
2. **Evidence collection** — register photographs, videos, inspection reports, delivery documents, samples and other evidence references. Each evidence record can retain a managed-storage key or external reference and an optional SHA-256 digest.
3. **Supplier communication** — log inbound and outbound email, SMS, phone, meeting or portal communication, including timestamps and next follow-up dates.
4. **Submitted** — the claim has been formally sent to the supplier.
5. **Decision** — the supplier response is recorded as accepted, partially accepted or rejected. An approved amount cannot exceed the requested amount; partial acceptance must be strictly between zero and the request.
6. **Financial settlement** — an accepted claim is settled only by linking a posted supplier credit note from the same organization and supplier. If the claim references a bill or physical return, the credit note must match those references. Its currency and amount must fit the approved claim.
7. **Closed** — the case is closed after its outcome is documented.

## Separation of operational and financial records

- A claim is not itself a stock movement.
- A physical return is posted through the Purchasing Engine and reduces stock only once.
- A supplier credit note is posted through the Payables Engine and reduces the payable only once.
- A claim becomes financially settled only after that credit note has been posted and linked.
- Replacement delivery, cash compensation outside AP credit notes and supplier debit-note workflows are not yet automated.

## Evidence storage boundary

The current increment stores evidence metadata and references, not uploaded file bytes. A deployment must integrate a managed file-storage service before exposing upload controls. That integration must enforce authorization, organization isolation, malware scanning, retention policy and private access; public file URLs must not be assumed.

## Service entry points

- `create_supplier_claim(...)`
- `add_supplier_claim_evidence(...)`
- `record_supplier_claim_communication(...)`
- `transition_supplier_claim(...)`
- `get_supplier_claim_follow_ups(...)` — returns due and overdue follow-ups for the manager's work queue.
- `settle_supplier_claim(...)`

## Remaining work

- Secure evidence upload/download integration and retention controls.
- Replacement-delivery workflows and reconciliation against the original claim.
- Supplier performance analytics (defect rate, shortage rate, response time and recovery rate).
- Role-based permissions, approval delegation and customer-facing/manager-facing screens.
