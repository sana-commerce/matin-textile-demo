BEGIN;

CREATE TABLE IF NOT EXISTS sana_fx_revaluation_run (
 id UUID PRIMARY KEY,
 ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
 fiscal_period_id UUID NOT NULL REFERENCES sana_fiscal_period(id) ON DELETE RESTRICT,
 as_of_date DATE NOT NULL,
 base_currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
 rounding_mode VARCHAR(24) NOT NULL CHECK (rounding_mode IN ('ROUND_HALF_UP','ROUND_HALF_EVEN','ROUND_DOWN')),
 journal_id UUID UNIQUE REFERENCES sana_journal(id) ON DELETE RESTRICT,
 idempotency_key VARCHAR(120) NOT NULL,
 created_by UUID,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (ledger_id,idempotency_key),
 UNIQUE (ledger_id,as_of_date)
);

CREATE TABLE IF NOT EXISTS sana_fx_revaluation_item (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 run_id UUID NOT NULL REFERENCES sana_fx_revaluation_run(id) ON DELETE RESTRICT,
 ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
 obligation_id UUID NOT NULL REFERENCES sana_obligation(id) ON DELETE RESTRICT,
 currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
 rate_id UUID NOT NULL REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
 closing_rate NUMERIC(30,12) NOT NULL CHECK (closing_rate>0),
 outstanding_minor NUMERIC(20,0) NOT NULL CHECK (outstanding_minor>0),
 carrying_base_minor NUMERIC(20,0) NOT NULL CHECK (carrying_base_minor>0),
 closing_base_minor NUMERIC(20,0) NOT NULL CHECK (closing_base_minor>0),
 unrealized_gain_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (unrealized_gain_minor>=0),
 unrealized_loss_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (unrealized_loss_minor>=0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (run_id,obligation_id),
 CHECK (NOT (unrealized_gain_minor>0 AND unrealized_loss_minor>0)),
 CHECK (abs(closing_base_minor-carrying_base_minor)=unrealized_gain_minor+unrealized_loss_minor)
);
CREATE INDEX IF NOT EXISTS ix_sana_fx_revaluation_items_obligation
 ON sana_fx_revaluation_item(ledger_id,obligation_id,created_at);

CREATE OR REPLACE FUNCTION sana_apply_fx_revaluation_item()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
 v_run_ledger UUID; v_as_of DATE; v_base CHAR(3);
 v_obligation_ledger UUID; v_currency CHAR(3); v_direction VARCHAR(12);
 v_outstanding NUMERIC(20,0); v_carrying NUMERIC(20,0);
 v_business UUID; v_rate NUMERIC(30,12);
BEGIN
 SELECT ledger_id,as_of_date,base_currency INTO v_run_ledger,v_as_of,v_base
 FROM sana_fx_revaluation_run WHERE id=NEW.run_id;
 IF NOT FOUND OR v_run_ledger<>NEW.ledger_id THEN
  RAISE EXCEPTION 'Revaluation run and item ledger must match';
 END IF;
 SELECT o.ledger_id,o.currency,o.direction,o.amount_minor-o.settled_minor,
        o.open_base_carrying_minor,l.business_instance_id
 INTO v_obligation_ledger,v_currency,v_direction,v_outstanding,v_carrying,v_business
 FROM sana_obligation o JOIN sana_ledger l ON l.id=o.ledger_id
 WHERE o.id=NEW.obligation_id FOR UPDATE OF o;
 IF NOT FOUND OR v_obligation_ledger<>NEW.ledger_id THEN
  RAISE EXCEPTION 'Revaluation obligation must belong to the selected ledger';
 END IF;
 IF v_currency<>NEW.currency OR v_currency=v_base OR v_outstanding<=0
    OR v_carrying IS NULL OR v_carrying<>NEW.carrying_base_minor
    OR v_outstanding<>NEW.outstanding_minor THEN
  RAISE EXCEPTION 'Revaluation item does not match the current open foreign-currency obligation';
 END IF;
 SELECT rate INTO v_rate FROM sana_exchange_rate
 WHERE id=NEW.rate_id AND business_instance_id=v_business
   AND base_currency=NEW.currency AND quote_currency=v_base
   AND status='approved' AND effective_at<(v_as_of+INTERVAL '1 day');
 IF v_rate IS NULL OR v_rate<>NEW.closing_rate THEN
  RAISE EXCEPTION 'Closing rate must be approved and effective on the revaluation date';
 END IF;
 IF (v_direction='receivable' AND
      ((NEW.closing_base_minor>NEW.carrying_base_minor AND
        (NEW.unrealized_gain_minor<>NEW.closing_base_minor-NEW.carrying_base_minor OR NEW.unrealized_loss_minor<>0))
       OR (NEW.closing_base_minor<NEW.carrying_base_minor AND
        (NEW.unrealized_loss_minor<>NEW.carrying_base_minor-NEW.closing_base_minor OR NEW.unrealized_gain_minor<>0))))
    OR (v_direction='payable' AND
      ((NEW.closing_base_minor>NEW.carrying_base_minor AND
        (NEW.unrealized_loss_minor<>NEW.closing_base_minor-NEW.carrying_base_minor OR NEW.unrealized_gain_minor<>0))
       OR (NEW.closing_base_minor<NEW.carrying_base_minor AND
        (NEW.unrealized_gain_minor<>NEW.carrying_base_minor-NEW.closing_base_minor OR NEW.unrealized_loss_minor<>0)))) THEN
  RAISE EXCEPTION 'Unrealized FX gain/loss direction is inconsistent with obligation type';
 END IF;
 PERFORM set_config('sana.fx_revaluation','on',true);
 UPDATE sana_obligation SET open_base_carrying_minor=NEW.closing_base_minor,updated_at=now()
 WHERE id=NEW.obligation_id;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_sana_apply_fx_revaluation_item ON sana_fx_revaluation_item;
CREATE TRIGGER trg_sana_apply_fx_revaluation_item
 BEFORE INSERT ON sana_fx_revaluation_item
 FOR EACH ROW EXECUTE FUNCTION sana_apply_fx_revaluation_item();

CREATE OR REPLACE FUNCTION sana_reject_fx_revaluation_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'FX revaluation runs and snapshots are append-only'; END;
$$;
DROP TRIGGER IF EXISTS trg_sana_fx_revaluation_run_immutable ON sana_fx_revaluation_run;
CREATE TRIGGER trg_sana_fx_revaluation_run_immutable
 BEFORE UPDATE OR DELETE ON sana_fx_revaluation_run
 FOR EACH ROW EXECUTE FUNCTION sana_reject_fx_revaluation_mutation();
DROP TRIGGER IF EXISTS trg_sana_fx_revaluation_item_immutable ON sana_fx_revaluation_item;
CREATE TRIGGER trg_sana_fx_revaluation_item_immutable
 BEFORE UPDATE OR DELETE ON sana_fx_revaluation_item
 FOR EACH ROW EXECUTE FUNCTION sana_reject_fx_revaluation_mutation();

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
    AND current_setting('sana.fx_revaluation',true) IS DISTINCT FROM 'on' THEN
  RAISE EXCEPTION 'Base carrying balance changes must use FX settlement or revaluation services';
 END IF;
 RETURN NEW;
END;
$$;

COMMIT;
