-- Append-only, whole-run reversal of FX period-end revaluations.
BEGIN;

-- A same-date valuation may be recalculated after its prior run is reversed.
-- The service serializes active-run checks by locking the ledger row.
ALTER TABLE sana_fx_revaluation_run
    DROP CONSTRAINT IF EXISTS sana_fx_revaluation_run_ledger_id_as_of_date_key;

CREATE TABLE IF NOT EXISTS sana_fx_revaluation_reversal (
    id UUID PRIMARY KEY,
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
    original_run_id UUID NOT NULL UNIQUE REFERENCES sana_fx_revaluation_run(id) ON DELETE RESTRICT,
    fiscal_period_id UUID NOT NULL REFERENCES sana_fiscal_period(id) ON DELETE RESTRICT,
    reversal_date DATE NOT NULL,
    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    reversal_journal_id UUID UNIQUE REFERENCES sana_journal(id) ON DELETE RESTRICT,
    idempotency_key VARCHAR(120) NOT NULL,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (ledger_id,idempotency_key)
);

CREATE OR REPLACE FUNCTION sana_apply_fx_revaluation_reversal()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_run_ledger UUID;
    v_journal_ledger UUID;
    v_journal_status VARCHAR(16);
    v_journal_source_type VARCHAR(60);
    v_journal_source_id UUID;
    v_journal_period UUID;
    v_journal_date DATE;
    v_period_ledger UUID;
    v_period_status VARCHAR(16);
    v_period_start DATE;
    v_period_end DATE;
    v_item RECORD;
    v_current_outstanding NUMERIC(20,0);
    v_current_carrying NUMERIC(20,0);
BEGIN
    SELECT ledger_id INTO v_run_ledger
    FROM sana_fx_revaluation_run WHERE id=NEW.original_run_id FOR UPDATE;
    IF NOT FOUND OR v_run_ledger IS DISTINCT FROM NEW.ledger_id THEN
        RAISE EXCEPTION 'Revaluation reversal must reference a run in the same ledger';
    END IF;

    SELECT ledger_id,status,starts_on,ends_on
    INTO v_period_ledger,v_period_status,v_period_start,v_period_end
    FROM sana_fiscal_period WHERE id=NEW.fiscal_period_id FOR UPDATE;
    IF NOT FOUND OR v_period_ledger IS DISTINCT FROM NEW.ledger_id
       OR v_period_status IS DISTINCT FROM 'open'
       OR NEW.reversal_date NOT BETWEEN v_period_start AND v_period_end THEN
        RAISE EXCEPTION 'FX revaluation reversal requires an open matching fiscal period';
    END IF;

    IF NEW.reversal_journal_id IS NOT NULL THEN
        SELECT ledger_id,status,source_type,source_id,fiscal_period_id,journal_date
        INTO v_journal_ledger,v_journal_status,v_journal_source_type,v_journal_source_id,
             v_journal_period,v_journal_date
        FROM sana_journal WHERE id=NEW.reversal_journal_id;
        IF v_journal_ledger IS DISTINCT FROM NEW.ledger_id
           OR v_journal_status IS DISTINCT FROM 'posted'
           OR v_journal_source_type IS DISTINCT FROM 'fx_revaluation_reversal'
           OR v_journal_source_id IS DISTINCT FROM NEW.id
           OR v_journal_period IS DISTINCT FROM NEW.fiscal_period_id
           OR v_journal_date IS DISTINCT FROM NEW.reversal_date THEN
            RAISE EXCEPTION 'Revaluation reversal journal must match the posted reversal event';
        END IF;
    END IF;

    FOR v_item IN
        SELECT obligation_id,outstanding_minor,carrying_base_minor,closing_base_minor
        FROM sana_fx_revaluation_item WHERE run_id=NEW.original_run_id
        ORDER BY obligation_id
    LOOP
        SELECT amount_minor-settled_minor,open_base_carrying_minor
        INTO v_current_outstanding,v_current_carrying
        FROM sana_obligation
        WHERE id=v_item.obligation_id AND ledger_id=NEW.ledger_id
        FOR UPDATE;
        IF NOT FOUND OR v_current_outstanding<>v_item.outstanding_minor
           OR v_current_carrying IS DISTINCT FROM v_item.closing_base_minor THEN
            RAISE EXCEPTION 'Cannot reverse FX revaluation after later settlement or valuation activity';
        END IF;
    END LOOP;

    PERFORM set_config('sana.fx_revaluation_reversal','on',true);
    UPDATE sana_obligation o
    SET open_base_carrying_minor=i.carrying_base_minor,updated_at=now()
    FROM sana_fx_revaluation_item i
    WHERE i.run_id=NEW.original_run_id
      AND o.id=i.obligation_id AND o.ledger_id=NEW.ledger_id;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_sana_apply_fx_revaluation_reversal
    ON sana_fx_revaluation_reversal;
CREATE TRIGGER trg_sana_apply_fx_revaluation_reversal
BEFORE INSERT ON sana_fx_revaluation_reversal
FOR EACH ROW EXECUTE FUNCTION sana_apply_fx_revaluation_reversal();

CREATE OR REPLACE FUNCTION sana_reject_fx_revaluation_reversal_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'FX revaluation reversals are append-only';
END;
$$;
DROP TRIGGER IF EXISTS trg_sana_fx_revaluation_reversal_immutable
    ON sana_fx_revaluation_reversal;
CREATE TRIGGER trg_sana_fx_revaluation_reversal_immutable
BEFORE UPDATE OR DELETE ON sana_fx_revaluation_reversal
FOR EACH ROW EXECUTE FUNCTION sana_reject_fx_revaluation_reversal_mutation();

CREATE OR REPLACE FUNCTION sana_protect_obligation_balance()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.ledger_id,NEW.party_id,NEW.direction,NEW.document_type,NEW.document_id,
        NEW.currency,NEW.amount_minor,NEW.base_currency,NEW.amount_base_minor,
        NEW.currency_minor_unit_digits,NEW.base_currency_minor_unit_digits,
        NEW.exchange_rate_id,NEW.exchange_rate,NEW.fx_rounding_mode)
       IS DISTINCT FROM
       (OLD.ledger_id,OLD.party_id,OLD.direction,OLD.document_type,OLD.document_id,
        OLD.currency,OLD.amount_minor,OLD.base_currency,OLD.amount_base_minor,
        OLD.currency_minor_unit_digits,OLD.base_currency_minor_unit_digits,
        OLD.exchange_rate_id,OLD.exchange_rate,OLD.fx_rounding_mode) THEN
        RAISE EXCEPTION 'Obligation identity and original FX snapshot are immutable';
    END IF;
    IF (NEW.settled_minor,NEW.status) IS DISTINCT FROM (OLD.settled_minor,OLD.status)
       AND current_setting('sana.obligation_settlement',true) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION 'Obligation settlement changes must use settlement services';
    END IF;
    IF (NEW.settled_base_minor,NEW.open_base_carrying_minor)
       IS DISTINCT FROM (OLD.settled_base_minor,OLD.open_base_carrying_minor)
       AND current_setting('sana.fx_settlement',true) IS DISTINCT FROM 'on'
       AND current_setting('sana.fx_revaluation',true) IS DISTINCT FROM 'on'
       AND current_setting('sana.fx_revaluation_reversal',true) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION 'Base carrying balance changes must use FX settlement, revaluation or reversal services';
    END IF;
    RETURN NEW;
END;
$$;

COMMIT;
