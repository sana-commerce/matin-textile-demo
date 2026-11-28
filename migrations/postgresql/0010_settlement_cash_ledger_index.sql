-- Efficient ledger-scoped aggregation of cash settlement allocations.
BEGIN;
CREATE INDEX IF NOT EXISTS ix_sana_settlement_cash_ledger
    ON sana_settlement_allocation(ledger_id, cash_transaction_id);
COMMIT;
