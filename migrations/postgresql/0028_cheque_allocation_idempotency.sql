-- Make cheque earmarking safely retryable without creating duplicate allocations.
BEGIN;

ALTER TABLE sana_cheque_allocation
    ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(120);

CREATE UNIQUE INDEX IF NOT EXISTS ux_sana_cheque_allocation_idempotency
    ON sana_cheque_allocation(ledger_id,idempotency_key)
    WHERE idempotency_key IS NOT NULL;

-- Require keys on new allocations only. Historical allocation rows remain
-- readable and any independent append-only controls remain authoritative.
CREATE OR REPLACE FUNCTION sana_require_cheque_allocation_idempotency()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.idempotency_key IS NULL
       OR length(NEW.idempotency_key) NOT BETWEEN 1 AND 120 THEN
        RAISE EXCEPTION 'A stable cheque allocation idempotency key is required';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_cheque_allocation_idempotency_guard ON sana_cheque_allocation;
CREATE TRIGGER sana_cheque_allocation_idempotency_guard
BEFORE INSERT ON sana_cheque_allocation
FOR EACH ROW EXECUTE FUNCTION sana_require_cheque_allocation_idempotency();

COMMIT;
