# SANA Foundation — Finance & Treasury service layer

## Scope added in this increment

- Double-entry journal validation and atomic posting of draft journal entries.
- Organization-scoped, active ledger-account validation before posting.
- Received checks remain in treasury custody until a separate allocation is recorded.
- Partial allocations are supported; aggregate allocations cannot exceed the face value.
- Check and journal operations use database transactions and row-level locks on PostgreSQL.

## Money and accounting invariants

- Amounts are integer minor units; floating-point money is prohibited.
- A journal entry must have at least two non-zero lines.
- A line cannot contain both debit and credit.
- Debit and credit totals must balance in one currency.
- Posted entries cannot be posted a second time through this service.
- A check allocation is a separate record and does not rewrite the original receipt.

## Current limitations / next engineering tasks

- Add explicit reversal entries rather than editing posted journals.
- Add target existence and organization-scope validation for each allocation target type.
- Add idempotency keys and concurrency integration tests against PostgreSQL.
- Add check return, transfer, endorsement, deposit, clearance and bounce state transitions.
- Add migration revision and run the suite against a provisioned PostgreSQL database before deployment.
- These services are not yet wired into the legacy SQLite demo UI and must not be represented as live production functionality.
