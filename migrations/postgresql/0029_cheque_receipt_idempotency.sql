-- Make cheque receipt retry-safe: one receipt request must never create duplicate custody records.
BEGIN;

ALTER TABLE sana_cheque
    ADD COLUMN IF NOT EXISTS receipt_idempotency_key VARCHAR(120);

CREATE UNIQUE INDEX IF NOT EXISTS ux_sana_cheque_receipt_idempotency
    ON sana_cheque(ledger_id,receipt_idempotency_key)
    WHERE receipt_idempotency_key IS NOT NULL;

ALTER TABLE sana_cheque
    ADD CONSTRAINT ck_sana_cheque_receipt_idempotency
    CHECK (receipt_idempotency_key IS NOT NULL
       AND length(receipt_idempotency_key) BETWEEN 1 AND 120)
    NOT VALID;

COMMIT;
