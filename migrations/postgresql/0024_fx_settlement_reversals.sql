BEGIN;

CREATE TABLE IF NOT EXISTS sana_fx_settlement_reversal (
 id UUID PRIMARY KEY,
 ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
 original_fx_settlement_id UUID NOT NULL REFERENCES sana_fx_settlement(id) ON DELETE RESTRICT,
 obligation_id UUID NOT NULL REFERENCES sana_obligation(id) ON DELETE RESTRICT,
 refund_cash_transaction_id UUID NOT NULL UNIQUE REFERENCES sana_cash_transaction(id) ON DELETE RESTRICT,
 refund_cash_journal_id UUID NOT NULL REFERENCES sana_journal(id) ON DELETE RESTRICT,
 reversal_journal_id UUID NOT NULL UNIQUE REFERENCES sana_journal(id) ON DELETE RESTRICT,
 obligation_amount_minor NUMERIC(20,0) NOT NULL CHECK (obligation_amount_minor>0),
 original_settlement_amount_minor NUMERIC(20,0) NOT NULL CHECK (original_settlement_amount_minor>0),
 original_settlement_base_minor NUMERIC(20,0) NOT NULL CHECK (original_settlement_base_minor>0),
 carrying_base_minor NUMERIC(20,0) NOT NULL CHECK (carrying_base_minor>0),
 reversed_realized_gain_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (reversed_realized_gain_minor>=0),
 reversed_realized_loss_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (reversed_realized_loss_minor>=0),
 refund_currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
 refund_amount_minor NUMERIC(20,0) NOT NULL CHECK (refund_amount_minor>0),
 refund_base_minor NUMERIC(20,0) NOT NULL CHECK (refund_base_minor>0),
 refund_exchange_rate_id UUID REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
 refund_exchange_rate NUMERIC(30,12) NOT NULL CHECK (refund_exchange_rate>0),
 rounding_mode VARCHAR(24) NOT NULL CHECK (rounding_mode IN ('ROUND_HALF_UP','ROUND_HALF_EVEN','ROUND_DOWN')),
 reason TEXT NOT NULL CHECK (length(trim(reason))>0),
 effective_date DATE NOT NULL,
 idempotency_key VARCHAR(120) NOT NULL,
 created_by UUID,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (ledger_id,idempotency_key),
 CHECK (NOT (reversed_realized_gain_minor>0 AND reversed_realized_loss_minor>0))
);
CREATE INDEX IF NOT EXISTS ix_sana_fx_settlement_reversal_original
 ON sana_fx_settlement_reversal(ledger_id,original_fx_settlement_id,created_at);

CREATE OR REPLACE FUNCTION sana_apply_fx_settlement_reversal()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
 v_original_ledger UUID; v_original_obligation UUID; v_original_direction VARCHAR(12);
 v_original_amount NUMERIC(20,0); v_obligation_currency CHAR(3);
 v_settlement_currency CHAR(3); v_base_currency CHAR(3);
 v_party UUID; v_already_reversed NUMERIC(20,0);
 v_cash_ledger UUID; v_cash_direction CHAR(1); v_cash_currency CHAR(3);
 v_cash_amount NUMERIC(20,0); v_cash_status VARCHAR(16); v_cash_party UUID;
 v_cash_source_type VARCHAR(60); v_cash_source_id UUID; v_cash_journal UUID;
 v_cash_journal_status VARCHAR(16); v_cash_base NUMERIC(20,0);
 v_cash_journal_source_type VARCHAR(60); v_cash_journal_source_id UUID;
 v_reversal_journal_ledger UUID; v_reversal_journal_status VARCHAR(16);
 v_reversal_journal_source_type VARCHAR(60); v_reversal_journal_source_id UUID;
 v_rate NUMERIC(30,12); v_settled NUMERIC(20,0); v_amount NUMERIC(20,0);
 v_settled_base NUMERIC(20,0); v_open_base NUMERIC(20,0);
BEGIN
 SELECT ledger_id,obligation_id,direction,obligation_amount_minor,
        obligation_currency,settlement_currency,base_currency
 INTO v_original_ledger,v_original_obligation,v_original_direction,v_original_amount,
      v_obligation_currency,v_settlement_currency,v_base_currency
 FROM sana_fx_settlement WHERE id=NEW.original_fx_settlement_id FOR UPDATE;
 IF NOT FOUND OR v_original_ledger<>NEW.ledger_id OR v_original_obligation<>NEW.obligation_id THEN
  RAISE EXCEPTION 'FX reversal must reference its original settlement and ledger';
 END IF;
 SELECT COALESCE(SUM(obligation_amount_minor),0) INTO v_already_reversed
 FROM sana_fx_settlement_reversal WHERE original_fx_settlement_id=NEW.original_fx_settlement_id;
 IF v_already_reversed+NEW.obligation_amount_minor>v_original_amount THEN
  RAISE EXCEPTION 'Cumulative FX reversals exceed the original obligation allocation';
 END IF;
 IF NEW.refund_currency<>v_base_currency THEN
  SELECT rate INTO v_rate FROM sana_exchange_rate
   WHERE id=NEW.refund_exchange_rate_id
     AND business_instance_id=(SELECT business_instance_id FROM sana_ledger WHERE id=NEW.ledger_id)
     AND base_currency=NEW.refund_currency AND quote_currency=v_base_currency
     AND status='approved' AND effective_at<(NEW.effective_date+INTERVAL '1 day');
  IF v_rate IS NULL OR v_rate<>NEW.refund_exchange_rate THEN
   RAISE EXCEPTION 'Refund exchange rate must be approved and effective';
  END IF;
 ELSE
  IF NEW.refund_exchange_rate_id IS NOT NULL OR NEW.refund_exchange_rate<>1 THEN
   RAISE EXCEPTION 'Base-currency refund must use rate 1 without an FX rate ID';
  END IF;
 END IF;

 SELECT party_id,settled_minor,amount_minor,settled_base_minor,open_base_carrying_minor
 INTO v_party,v_settled,v_amount,v_settled_base,v_open_base
 FROM sana_obligation WHERE id=NEW.obligation_id AND ledger_id=NEW.ledger_id FOR UPDATE;
 IF NOT FOUND OR v_settled<NEW.obligation_amount_minor
    OR v_settled_base<NEW.carrying_base_minor THEN
  RAISE EXCEPTION 'FX reversal exceeds the current settled obligation balance';
 END IF;
 SELECT ledger_id,direction,currency,amount_minor,status,counterparty_party_id,
        source_type,source_id,journal_id
 INTO v_cash_ledger,v_cash_direction,v_cash_currency,v_cash_amount,v_cash_status,
      v_cash_party,v_cash_source_type,v_cash_source_id,v_cash_journal
 FROM sana_cash_transaction WHERE id=NEW.refund_cash_transaction_id FOR UPDATE;
 IF NOT FOUND OR v_cash_ledger<>NEW.ledger_id OR v_cash_status<>'confirmed'
    OR v_cash_currency<>NEW.refund_currency OR v_cash_amount<>NEW.refund_amount_minor
    OR v_cash_party IS DISTINCT FROM v_party
    OR v_cash_source_type<>'fx_settlement_refund' OR v_cash_source_id<>NEW.id
    OR (v_original_direction='receivable' AND v_cash_direction<>'O')
    OR (v_original_direction='payable' AND v_cash_direction<>'I') THEN
  RAISE EXCEPTION 'Refund cash transaction does not match the FX reversal snapshot';
 END IF;
 IF v_cash_journal IS DISTINCT FROM NEW.refund_cash_journal_id THEN
  RAISE EXCEPTION 'Refund cash journal link does not match';
 END IF;
 SELECT status,source_type,source_id INTO v_cash_journal_status,v_cash_journal_source_type,v_cash_journal_source_id FROM sana_journal
 WHERE id=NEW.refund_cash_journal_id AND ledger_id=NEW.ledger_id;
 IF v_cash_journal_status IS DISTINCT FROM 'posted'
    OR v_cash_journal_source_type IS DISTINCT FROM 'cash_transaction'
    OR v_cash_journal_source_id IS DISTINCT FROM NEW.refund_cash_transaction_id THEN
  RAISE EXCEPTION 'Refund cash journal must be posted';
 END IF;
 SELECT COALESCE(SUM(base_debit_minor+base_credit_minor),0)/2 INTO v_cash_base
 FROM sana_journal_line WHERE journal_id=NEW.refund_cash_journal_id;
 IF v_cash_base<>NEW.refund_base_minor THEN
  RAISE EXCEPTION 'Refund cash journal base amount differs from reversal snapshot';
 END IF;
 SELECT ledger_id,status,source_type,source_id INTO v_reversal_journal_ledger,v_reversal_journal_status,
        v_reversal_journal_source_type,v_reversal_journal_source_id
 FROM sana_journal WHERE id=NEW.reversal_journal_id;
 IF v_reversal_journal_ledger IS DISTINCT FROM NEW.ledger_id
    OR v_reversal_journal_status IS DISTINCT FROM 'posted'
    OR v_reversal_journal_source_type IS DISTINCT FROM 'fx_settlement_reversal'
    OR v_reversal_journal_source_id IS DISTINCT FROM NEW.id THEN
  RAISE EXCEPTION 'FX reversal journal must be posted in the same ledger';
 END IF;
 IF NEW.reversed_realized_gain_minor+NEW.reversed_realized_loss_minor <>
    abs(NEW.original_settlement_base_minor-NEW.carrying_base_minor) THEN
  RAISE EXCEPTION 'Reversed realized FX amount does not reconcile to original settlement allocation';
 END IF;
 PERFORM set_config('sana.obligation_settlement','on',true);
 PERFORM set_config('sana.fx_settlement','on',true);
 UPDATE sana_obligation
 SET settled_minor=settled_minor-NEW.obligation_amount_minor,
     settled_base_minor=settled_base_minor-NEW.carrying_base_minor,
     open_base_carrying_minor=open_base_carrying_minor+NEW.carrying_base_minor,
     status=CASE WHEN settled_minor-NEW.obligation_amount_minor=0 THEN 'open'
                 WHEN settled_minor-NEW.obligation_amount_minor=amount_minor THEN 'settled'
                 ELSE 'partially_settled' END,
     updated_at=now()
 WHERE id=NEW.obligation_id;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_sana_apply_fx_settlement_reversal ON sana_fx_settlement_reversal;
CREATE TRIGGER trg_sana_apply_fx_settlement_reversal
 BEFORE INSERT ON sana_fx_settlement_reversal
 FOR EACH ROW EXECUTE FUNCTION sana_apply_fx_settlement_reversal();

CREATE OR REPLACE FUNCTION sana_reject_fx_settlement_reversal_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'FX settlement reversals are append-only'; END;
$$;
DROP TRIGGER IF EXISTS trg_sana_fx_settlement_reversal_immutable ON sana_fx_settlement_reversal;
CREATE TRIGGER trg_sana_fx_settlement_reversal_immutable
 BEFORE UPDATE OR DELETE ON sana_fx_settlement_reversal
 FOR EACH ROW EXECUTE FUNCTION sana_reject_fx_settlement_reversal_mutation();

COMMIT;
