-- Query indexes for consolidated party account statements.
BEGIN;

CREATE INDEX IF NOT EXISTS ix_sana_obligation_party_statement
    ON sana_obligation(ledger_id, party_id, issue_date, id);

CREATE INDEX IF NOT EXISTS ix_sana_settlement_party_statement
    ON sana_settlement_allocation(ledger_id, obligation_id, allocated_at, id);

CREATE INDEX IF NOT EXISTS ix_sana_settlement_cash_statement
    ON sana_settlement_allocation(cash_transaction_id);

CREATE INDEX IF NOT EXISTS ix_sana_reversal_party_statement
    ON sana_settlement_reversal(ledger_id, obligation_id, reversed_at, id);

CREATE INDEX IF NOT EXISTS ix_sana_cash_party_statement
    ON sana_cash_transaction(ledger_id, counterparty_party_id, effective_date, id);

CREATE INDEX IF NOT EXISTS ix_sana_cheque_party_holder
    ON sana_cheque(ledger_id, current_holder_party_id);

CREATE INDEX IF NOT EXISTS ix_sana_cheque_allocation_statement
    ON sana_cheque_allocation(ledger_id, obligation_id, allocated_at, id);

COMMIT;
