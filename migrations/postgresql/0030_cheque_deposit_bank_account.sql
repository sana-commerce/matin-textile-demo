-- Preserve the exact bank account that accepted each deposited cheque.
BEGIN;

ALTER TABLE sana_cheque
    ADD COLUMN IF NOT EXISTS deposit_financial_account_id UUID
    REFERENCES sana_financial_account(id) ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS ix_sana_cheque_deposit_account
    ON sana_cheque(ledger_id,deposit_financial_account_id,status);

COMMIT;
