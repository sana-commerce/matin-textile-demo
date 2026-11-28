-- Make cheque earmarking safely retryable without creating duplicate allocations.
BEGIN;

ALTER TABLE sana_cheque_allocation
    ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(120);

CREATE UNIQUE INDEX IF NOT EXISTS ux_sana_cheque_allocation_idempotency
    ON sana_cheque_allocation(ledger_id,idempotency_key)
    WHERE idempotency_key IS NOT NULL;

ALTER TABLE sana_cheque_allocation
    ADD CONSTRAINT ck_sana_cheque_allocation_idempotency
    CHECK (idempotency_key IS NOT NULL AND length(idempotency_key) BETWEEN 1 AND 120)
    NOT VALID;

COMMIT;
