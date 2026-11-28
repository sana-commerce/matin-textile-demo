-- Append-only compensating reversals for cash settlement allocations.
BEGIN;

CREATE TABLE IF NOT EXISTS sana_settlement_reversal (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
    original_allocation_id UUID NOT NULL REFERENCES sana_settlement_allocation(id) ON DELETE RESTRICT,
    obligation_id UUID NOT NULL REFERENCES sana_obligation(id) ON DELETE RESTRICT,
    amount_minor NUMERIC(20,0) NOT NULL CHECK (amount_minor > 0),
    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    reversed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    idempotency_key VARCHAR(120) NOT NULL,
    created_by UUID,
    UNIQUE (ledger_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS ix_sana_settlement_reversal_original
    ON sana_settlement_reversal(original_allocation_id, reversed_at);

CREATE OR REPLACE FUNCTION sana_apply_settlement_reversal()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    allocation_ledger UUID;
    allocation_obligation UUID;
    allocation_amount NUMERIC(20,0);
    obligation_ledger UUID;
    obligation_settled NUMERIC(20,0);
    obligation_amount NUMERIC(20,0);
    obligation_status VARCHAR(20);
    already_reversed NUMERIC(20,0);
BEGIN
    SELECT ledger_id, obligation_id, allocated_minor
      INTO allocation_ledger, allocation_obligation, allocation_amount
      FROM sana_settlement_allocation
     WHERE id=NEW.original_allocation_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Original settlement allocation does not exist';
    END IF;
    IF NEW.ledger_id <> allocation_ledger OR NEW.obligation_id <> allocation_obligation THEN
        RAISE EXCEPTION 'Reversal ledger and obligation must match original allocation';
    END IF;

    SELECT COALESCE(SUM(amount_minor),0) INTO already_reversed
      FROM sana_settlement_reversal
     WHERE original_allocation_id=NEW.original_allocation_id;
    IF already_reversed + NEW.amount_minor > allocation_amount THEN
        RAISE EXCEPTION 'Cumulative reversals exceed original allocation';
    END IF;

    SELECT ledger_id, settled_minor, amount_minor, status
      INTO obligation_ledger, obligation_settled, obligation_amount, obligation_status
      FROM sana_obligation
     WHERE id=NEW.obligation_id
     FOR UPDATE;
    IF NOT FOUND OR obligation_ledger <> NEW.ledger_id THEN
        RAISE EXCEPTION 'Reversal obligation does not belong to ledger';
    END IF;
    IF obligation_status = 'cancelled' THEN
        RAISE EXCEPTION 'A cancelled obligation cannot be settlement-reversed';
    END IF;
    IF obligation_settled < NEW.amount_minor THEN
        RAISE EXCEPTION 'Reversal exceeds currently settled obligation balance';
    END IF;

    PERFORM set_config('sana.obligation_settlement','on',true);
    UPDATE sana_obligation
       SET settled_minor=settled_minor-NEW.amount_minor,
           status=CASE
             WHEN settled_minor-NEW.amount_minor=0 THEN 'open'
             WHEN settled_minor-NEW.amount_minor=amount_minor THEN 'settled'
             ELSE 'partially_settled'
           END,
           updated_at=now()
     WHERE id=NEW.obligation_id;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_settlement_reversal_guard ON sana_settlement_reversal;
CREATE TRIGGER sana_settlement_reversal_guard
BEFORE INSERT ON sana_settlement_reversal
FOR EACH ROW EXECUTE FUNCTION sana_apply_settlement_reversal();

CREATE OR REPLACE FUNCTION sana_reject_settlement_reversal_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Settlement reversals are append-only';
END;
$$;
DROP TRIGGER IF EXISTS sana_settlement_reversal_immutable ON sana_settlement_reversal;
CREATE TRIGGER sana_settlement_reversal_immutable
BEFORE UPDATE OR DELETE ON sana_settlement_reversal
FOR EACH ROW EXECUTE FUNCTION sana_reject_settlement_reversal_mutation();

COMMIT;
