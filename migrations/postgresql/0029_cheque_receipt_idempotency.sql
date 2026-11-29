-- Make cheque receipt retry-safe: one receipt request must never create duplicate custody records.
BEGIN;

ALTER TABLE sana_cheque
    ADD COLUMN IF NOT EXISTS receipt_idempotency_key VARCHAR(120);

CREATE UNIQUE INDEX IF NOT EXISTS ux_sana_cheque_receipt_idempotency
    ON sana_cheque(ledger_id,receipt_idempotency_key)
    WHERE receipt_idempotency_key IS NOT NULL;

-- Enforce the key for new receipts only. Historical cheque rows may legitimately
-- have no key and must remain eligible for later custody transitions.
CREATE OR REPLACE FUNCTION sana_require_cheque_receipt_idempotency()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.receipt_idempotency_key IS NULL
       OR length(NEW.receipt_idempotency_key) NOT BETWEEN 1 AND 120 THEN
        RAISE EXCEPTION 'A stable cheque receipt idempotency key is required';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_cheque_receipt_idempotency_guard ON sana_cheque;
CREATE TRIGGER sana_cheque_receipt_idempotency_guard
BEFORE INSERT ON sana_cheque
FOR EACH ROW EXECUTE FUNCTION sana_require_cheque_receipt_idempotency();

COMMIT;
