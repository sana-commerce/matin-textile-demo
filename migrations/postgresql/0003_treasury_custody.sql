-- SANA Treasury: cheque custody and optional later allocation.
-- Receipt creates a custody record only; it does not assign a payable/receivable.
BEGIN;

CREATE TABLE IF NOT EXISTS sana_cheque_allocation (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id),
    cheque_id UUID NOT NULL REFERENCES sana_cheque(id) ON DELETE RESTRICT,
    obligation_type VARCHAR(60) NOT NULL,
    obligation_id UUID NOT NULL,
    allocated_minor NUMERIC(20,0) NOT NULL CHECK (allocated_minor > 0),
    currency CHAR(3) NOT NULL,
    allocated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by UUID
);

CREATE INDEX IF NOT EXISTS ix_sana_cheque_allocation_obligation
    ON sana_cheque_allocation(obligation_type, obligation_id);
CREATE INDEX IF NOT EXISTS ix_sana_cheque_allocation_cheque
    ON sana_cheque_allocation(cheque_id);

-- Keep ledger and currency aligned; serialize concurrent allocations on cheque row.
CREATE OR REPLACE FUNCTION sana_validate_cheque_allocation()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    cheque_ledger UUID;
    cheque_amount NUMERIC(20,0);
    cheque_currency CHAR(3);
    cheque_status VARCHAR(24);
    allocated_total NUMERIC(20,0);
BEGIN
    SELECT ledger_id, amount_minor, currency, status
      INTO cheque_ledger, cheque_amount, cheque_currency, cheque_status
      FROM sana_cheque WHERE id=NEW.cheque_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Cheque does not exist';
    END IF;
    IF NEW.ledger_id <> cheque_ledger OR NEW.currency <> cheque_currency THEN
        RAISE EXCEPTION 'Allocation ledger and currency must match cheque';
    END IF;
    IF cheque_status NOT IN ('in_custody','endorsed') THEN
        RAISE EXCEPTION 'Only cheques held by the business may be allocated';
    END IF;
    SELECT COALESCE(SUM(allocated_minor),0) INTO allocated_total
      FROM sana_cheque_allocation
      WHERE cheque_id=NEW.cheque_id AND id <> NEW.id;
    IF allocated_total + NEW.allocated_minor > cheque_amount THEN
        RAISE EXCEPTION 'Cheque allocations exceed cheque face value';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_cheque_allocation_guard ON sana_cheque_allocation;
CREATE TRIGGER sana_cheque_allocation_guard
BEFORE INSERT OR UPDATE ON sana_cheque_allocation
FOR EACH ROW EXECUTE FUNCTION sana_validate_cheque_allocation();

-- A cheque must retain a complete custody trail. Direct status/holder edits are blocked;
-- state changes must be made by the treasury service and recorded as events.
CREATE OR REPLACE FUNCTION sana_protect_cheque_custody()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.status, NEW.current_holder_type, NEW.current_holder_party_id)
       IS DISTINCT FROM
       (OLD.status, OLD.current_holder_type, OLD.current_holder_party_id) THEN
        IF current_setting('sana.treasury_transition', true) IS DISTINCT FROM 'on' THEN
            RAISE EXCEPTION 'Cheque custody changes must use the treasury transition service';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_cheque_custody_guard ON sana_cheque;
CREATE TRIGGER sana_cheque_custody_guard
BEFORE UPDATE ON sana_cheque
FOR EACH ROW EXECUTE FUNCTION sana_protect_cheque_custody();

COMMIT;
