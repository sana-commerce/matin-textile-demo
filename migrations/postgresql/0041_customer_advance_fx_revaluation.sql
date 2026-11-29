BEGIN;

-- Customer advances are monetary liabilities: revalue their unapplied foreign
-- currency balance as part of the same ledger/date revaluation run.
CREATE TABLE IF NOT EXISTS sana_customer_advance_fx_revaluation_item (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 run_id UUID NOT NULL REFERENCES sana_fx_revaluation_run(id) ON DELETE RESTRICT,
 ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
 advance_id UUID NOT NULL REFERENCES sana_customer_advance(id) ON DELETE RESTRICT,
 currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
 rate_id UUID NOT NULL REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
 closing_rate NUMERIC(30,12) NOT NULL CHECK (closing_rate>0),
 outstanding_minor NUMERIC(20,0) NOT NULL CHECK (outstanding_minor>0),
 carrying_base_minor NUMERIC(20,0) NOT NULL CHECK (carrying_base_minor>0),
 closing_base_minor NUMERIC(20,0) NOT NULL CHECK (closing_base_minor>0),
 unrealized_gain_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (unrealized_gain_minor>=0),
 unrealized_loss_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (unrealized_loss_minor>=0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(run_id,advance_id),
 CHECK (NOT (unrealized_gain_minor>0 AND unrealized_loss_minor>0)),
 CHECK (abs(closing_base_minor-carrying_base_minor)=unrealized_gain_minor+unrealized_loss_minor)
);
CREATE INDEX IF NOT EXISTS ix_sana_customer_advance_fx_revaluation
 ON sana_customer_advance_fx_revaluation_item(ledger_id,advance_id,created_at);

CREATE OR REPLACE FUNCTION sana_apply_customer_advance_fx_revaluation_item()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
 v_run_ledger UUID; v_as_of DATE; v_base CHAR(3); v_run_journal UUID; v_run_period UUID;
 v_advance_ledger UUID; v_advance_party UUID; v_currency CHAR(3); v_native NUMERIC(20,0);
 v_carrying NUMERIC(20,0); v_applied NUMERIC(20,0); v_business UUID;
 v_rate NUMERIC(30,12); v_period UUID; v_period_status VARCHAR(16);
 v_period_start DATE; v_period_end DATE; v_journal_ledger UUID; v_journal_period UUID; v_journal_date DATE; v_journal_status VARCHAR(16);
 v_journal_source_type VARCHAR(60); v_journal_source_id UUID;
 v_advance_account UUID; v_gain_account UUID; v_loss_account UUID;
 v_expected_gain NUMERIC(20,0); v_expected_loss NUMERIC(20,0);
 v_line_count INTEGER;
BEGIN
 SELECT ledger_id,as_of_date,base_currency,journal_id,fiscal_period_id
   INTO v_run_ledger,v_as_of,v_base,v_run_journal,v_run_period
   FROM sana_fx_revaluation_run WHERE id=NEW.run_id;
 IF NOT FOUND OR v_run_ledger<>NEW.ledger_id THEN
   RAISE EXCEPTION 'Advance revaluation run and item ledger must match';
 END IF;
 SELECT status,starts_on,ends_on INTO v_period_status,v_period_start,v_period_end
   FROM sana_fiscal_period p JOIN sana_fx_revaluation_run r ON r.fiscal_period_id=p.id
  WHERE r.id=NEW.run_id AND p.ledger_id=NEW.ledger_id FOR UPDATE OF p;
 IF NOT FOUND OR v_period_status<>'open' OR v_as_of NOT BETWEEN v_period_start AND v_period_end THEN
   RAISE EXCEPTION 'Advance revaluation requires the run fiscal period to remain open';
 END IF;
 PERFORM 1 FROM sana_ledger WHERE id=NEW.ledger_id AND status='open' FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'Advance revaluation requires an open ledger'; END IF;
 PERFORM 1 FROM sana_fx_revaluation_run WHERE id=NEW.run_id AND ledger_id=NEW.ledger_id FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'Advance revaluation run disappeared'; END IF;
 SELECT a.ledger_id,a.party_id,a.currency,a.amount_minor,a.open_base_carrying_minor,l.business_instance_id
   INTO v_advance_ledger,v_advance_party,v_currency,v_native,v_carrying,v_business
   FROM sana_customer_advance a JOIN sana_ledger l ON l.id=a.ledger_id
  WHERE a.id=NEW.advance_id FOR UPDATE OF a;
 IF NOT FOUND OR v_advance_ledger<>NEW.ledger_id OR v_currency<>NEW.currency
    OR v_currency=v_base OR v_carrying IS NULL OR v_carrying<>NEW.carrying_base_minor THEN
   RAISE EXCEPTION 'Advance revaluation item does not match current foreign-currency receipt';
 END IF;
 SELECT COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application
                  WHERE advance_id=NEW.advance_id),0)
      - COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application_reversal
                  WHERE advance_id=NEW.advance_id),0)
   INTO v_applied;
 IF v_native-v_applied<>NEW.outstanding_minor OR v_native-v_applied<=0 THEN
   RAISE EXCEPTION 'Advance revaluation item does not match current unapplied foreign balance';
 END IF;
 SELECT rate INTO v_rate FROM sana_exchange_rate
  WHERE id=NEW.rate_id AND business_instance_id=v_business
    AND base_currency=NEW.currency AND quote_currency=v_base
    AND status='approved' AND effective_at<(v_as_of+INTERVAL '1 day');
 IF v_rate IS NULL OR v_rate<>NEW.closing_rate THEN
   RAISE EXCEPTION 'Advance closing rate must be approved and effective on the revaluation date';
 END IF;

 -- Customer advances are liabilities: a higher base carrying value is a loss,
 -- while a lower base carrying value is a gain.
 v_expected_gain:=GREATEST(NEW.carrying_base_minor-NEW.closing_base_minor,0);
 v_expected_loss:=GREATEST(NEW.closing_base_minor-NEW.carrying_base_minor,0);
 IF NEW.unrealized_gain_minor<>v_expected_gain OR NEW.unrealized_loss_minor<>v_expected_loss THEN
   RAISE EXCEPTION 'Customer advance unrealized FX gain/loss direction is inconsistent with liability accounting';
 END IF;
 IF (v_expected_gain>0 OR v_expected_loss>0) AND v_run_journal IS NULL THEN
   RAISE EXCEPTION 'A non-zero customer advance revaluation requires the parent posted journal';
 END IF;

 IF v_run_journal IS NOT NULL THEN
   SELECT ledger_id,status,source_type,source_id,fiscal_period_id,journal_date
     INTO v_journal_ledger,v_journal_status,v_journal_source_type,v_journal_source_id,v_journal_period,v_journal_date
     FROM sana_journal WHERE id=v_run_journal FOR KEY SHARE;
   IF v_journal_ledger IS DISTINCT FROM NEW.ledger_id OR v_journal_status IS DISTINCT FROM 'posted'
      OR v_journal_source_type IS DISTINCT FROM 'fx_revaluation'
      OR v_journal_source_id IS DISTINCT FROM NEW.run_id
      OR v_journal_period IS DISTINCT FROM v_run_period OR v_journal_date IS DISTINCT FROM v_as_of THEN
     RAISE EXCEPTION 'Advance revaluation must belong to the posted parent revaluation journal';
   END IF;
   SELECT COUNT(*) INTO v_line_count FROM sana_journal_line
    WHERE journal_id=v_run_journal AND currency=v_base;
   IF v_line_count<2 THEN
     RAISE EXCEPTION 'Parent revaluation journal is missing its balanced FX lines';
   END IF;
 END IF;

 SELECT account_id INTO v_advance_account FROM sana_ledger_account_mapping
  WHERE ledger_id=NEW.ledger_id AND mapping_code='customer_advances';
 SELECT account_id INTO v_gain_account FROM sana_ledger_account_mapping
  WHERE ledger_id=NEW.ledger_id AND mapping_code='fx_unrealized_gain';
 SELECT account_id INTO v_loss_account FROM sana_ledger_account_mapping
  WHERE ledger_id=NEW.ledger_id AND mapping_code='fx_unrealized_loss';
 IF v_advance_account IS NULL
    OR (v_expected_gain>0 AND v_gain_account IS NULL)
    OR (v_expected_loss>0 AND v_loss_account IS NULL) THEN
   RAISE EXCEPTION 'Customer advance and unrealized FX mappings are required';
 END IF;

 -- Validate the exact customer-advance journal legs, not merely the presence
 -- of two arbitrary base-currency lines in the parent journal.
 IF v_expected_gain>0 AND (
   NOT EXISTS (SELECT 1 FROM sana_journal_line
                WHERE journal_id=v_run_journal AND account_id=v_advance_account
                  AND party_id=v_advance_party AND currency=v_base
                  AND debit_minor=v_expected_gain AND credit_minor=0
                  AND base_debit_minor=v_expected_gain AND base_credit_minor=0)
   OR NOT EXISTS (SELECT 1 FROM sana_journal_line
                   WHERE journal_id=v_run_journal AND account_id=v_gain_account
                     AND party_id IS NULL AND currency=v_base
                     AND credit_minor=v_expected_gain AND debit_minor=0
                     AND base_credit_minor=v_expected_gain AND base_debit_minor=0)
 ) THEN
   RAISE EXCEPTION 'Customer advance revaluation gain journal lines do not match the item snapshot';
 END IF;
 IF v_expected_loss>0 AND (
   NOT EXISTS (SELECT 1 FROM sana_journal_line
                WHERE journal_id=v_run_journal AND account_id=v_loss_account
                  AND party_id IS NULL AND currency=v_base
                  AND debit_minor=v_expected_loss AND credit_minor=0
                  AND base_debit_minor=v_expected_loss AND base_credit_minor=0)
   OR NOT EXISTS (SELECT 1 FROM sana_journal_line
                   WHERE journal_id=v_run_journal AND account_id=v_advance_account
                     AND party_id=v_advance_party AND currency=v_base
                     AND credit_minor=v_expected_loss AND debit_minor=0
                     AND base_credit_minor=v_expected_loss AND base_debit_minor=0)
 ) THEN
   RAISE EXCEPTION 'Customer advance revaluation loss journal lines do not match the item snapshot';
 END IF;

 PERFORM set_config('sana.customer_advance_balance','on',true);
 UPDATE sana_customer_advance SET open_base_carrying_minor=NEW.closing_base_minor
  WHERE id=NEW.advance_id AND ledger_id=NEW.ledger_id;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_sana_apply_customer_advance_fx_revaluation_item
 ON sana_customer_advance_fx_revaluation_item;
CREATE TRIGGER trg_sana_apply_customer_advance_fx_revaluation_item
 BEFORE INSERT ON sana_customer_advance_fx_revaluation_item
 FOR EACH ROW EXECUTE FUNCTION sana_apply_customer_advance_fx_revaluation_item();

CREATE OR REPLACE FUNCTION sana_reject_customer_advance_fx_revaluation_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Customer advance FX revaluation snapshots are append-only'; END;
$$;
DROP TRIGGER IF EXISTS trg_sana_customer_advance_fx_revaluation_immutable
 ON sana_customer_advance_fx_revaluation_item;
CREATE TRIGGER trg_sana_customer_advance_fx_revaluation_immutable
 BEFORE UPDATE OR DELETE ON sana_customer_advance_fx_revaluation_item
 FOR EACH ROW EXECUTE FUNCTION sana_reject_customer_advance_fx_revaluation_mutation();

-- Extend whole-run reversal: only restore the advance carrying snapshot if no
-- subsequent allocation, reversal, or revaluation changed the open balance.
CREATE OR REPLACE FUNCTION sana_apply_fx_revaluation_reversal()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
 v_run_ledger UUID; v_original_journal UUID; v_original_date DATE; v_original_journal_ledger UUID;
 v_original_journal_status VARCHAR(16); v_original_source_type VARCHAR(60); v_original_source_id UUID;
 v_journal_ledger UUID; v_journal_status VARCHAR(16);
 v_journal_source_type VARCHAR(60); v_journal_source_id UUID; v_journal_period UUID;
 v_journal_date DATE; v_period_ledger UUID; v_period_status VARCHAR(16);
 v_period_start DATE; v_period_end DATE; v_item RECORD;
 v_current_outstanding NUMERIC(20,0); v_current_carrying NUMERIC(20,0);
 v_native NUMERIC(20,0); v_applied NUMERIC(20,0);
BEGIN
 -- Lock period first, then ledger, then original run and its open items.
 SELECT ledger_id,status,starts_on,ends_on INTO v_period_ledger,v_period_status,v_period_start,v_period_end
  FROM sana_fiscal_period WHERE id=NEW.fiscal_period_id FOR UPDATE;
 IF NOT FOUND OR v_period_ledger IS DISTINCT FROM NEW.ledger_id
    OR v_period_status IS DISTINCT FROM 'open'
    OR NEW.reversal_date NOT BETWEEN v_period_start AND v_period_end THEN
   RAISE EXCEPTION 'FX revaluation reversal requires an open matching fiscal period';
 END IF;
 PERFORM 1 FROM sana_ledger WHERE id=NEW.ledger_id AND status='open' FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'FX revaluation reversal requires an open ledger'; END IF;
 SELECT ledger_id,journal_id,as_of_date INTO v_run_ledger,v_original_journal,v_original_date FROM sana_fx_revaluation_run
  WHERE id=NEW.original_run_id FOR UPDATE;
 IF NOT FOUND OR v_run_ledger IS DISTINCT FROM NEW.ledger_id THEN
   RAISE EXCEPTION 'Revaluation reversal must reference a run in the same ledger';
 END IF;
 IF NEW.reversal_date < v_original_date THEN
   RAISE EXCEPTION 'FX revaluation reversal cannot be dated before its original valuation';
 END IF;
 IF (v_original_journal IS NULL AND NEW.reversal_journal_id IS NOT NULL)
    OR (v_original_journal IS NOT NULL AND NEW.reversal_journal_id IS NULL) THEN
   RAISE EXCEPTION 'Revaluation reversal journal must exist exactly when the original run has a journal';
 END IF;
 IF v_original_journal IS NOT NULL THEN
   SELECT ledger_id,status,source_type,source_id
     INTO v_original_journal_ledger,v_original_journal_status,v_original_source_type,v_original_source_id
     FROM sana_journal WHERE id=v_original_journal;
   IF v_original_journal_ledger IS DISTINCT FROM NEW.ledger_id
      OR v_original_journal_status IS DISTINCT FROM 'posted'
      OR v_original_source_type IS DISTINCT FROM 'fx_revaluation'
      OR v_original_source_id IS DISTINCT FROM NEW.original_run_id THEN
     RAISE EXCEPTION 'Original revaluation journal provenance is invalid';
   END IF;
 END IF;
 IF NEW.reversal_journal_id IS NOT NULL THEN
   SELECT ledger_id,status,source_type,source_id,fiscal_period_id,journal_date
    INTO v_journal_ledger,v_journal_status,v_journal_source_type,v_journal_source_id,v_journal_period,v_journal_date
    FROM sana_journal WHERE id=NEW.reversal_journal_id;
   IF v_journal_ledger IS DISTINCT FROM NEW.ledger_id OR v_journal_status IS DISTINCT FROM 'posted'
      OR v_journal_source_type IS DISTINCT FROM 'fx_revaluation_reversal'
      OR v_journal_source_id IS DISTINCT FROM NEW.id OR v_journal_period IS DISTINCT FROM NEW.fiscal_period_id
      OR v_journal_date IS DISTINCT FROM NEW.reversal_date THEN
     RAISE EXCEPTION 'Revaluation reversal journal must match the posted reversal event';
   END IF;
 END IF;

 FOR v_item IN SELECT advance_id,outstanding_minor,carrying_base_minor,closing_base_minor
                FROM sana_customer_advance_fx_revaluation_item
               WHERE run_id=NEW.original_run_id ORDER BY advance_id
 LOOP
   PERFORM 1 FROM sana_customer_advance WHERE id=v_item.advance_id AND ledger_id=NEW.ledger_id FOR UPDATE;
   IF NOT FOUND THEN RAISE EXCEPTION 'Customer advance receipt disappeared before revaluation reversal'; END IF;
   SELECT amount_minor,open_base_carrying_minor INTO v_native,v_current_carrying
    FROM sana_customer_advance WHERE id=v_item.advance_id AND ledger_id=NEW.ledger_id;
   SELECT COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application WHERE advance_id=v_item.advance_id),0)
        - COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application_reversal WHERE advance_id=v_item.advance_id),0)
     INTO v_applied;
   v_current_outstanding:=v_native-v_applied;
   IF v_current_outstanding<>v_item.outstanding_minor
      OR v_current_carrying IS DISTINCT FROM v_item.closing_base_minor THEN
     RAISE EXCEPTION 'Cannot reverse advance revaluation after later allocation, reversal or valuation activity';
   END IF;
 END LOOP;


 FOR v_item IN SELECT obligation_id,outstanding_minor,carrying_base_minor,closing_base_minor
                FROM sana_fx_revaluation_item WHERE run_id=NEW.original_run_id ORDER BY obligation_id
 LOOP
   SELECT amount_minor-settled_minor,open_base_carrying_minor
    INTO v_current_outstanding,v_current_carrying
    FROM sana_obligation WHERE id=v_item.obligation_id AND ledger_id=NEW.ledger_id FOR UPDATE;
   IF NOT FOUND OR v_current_outstanding<>v_item.outstanding_minor
      OR v_current_carrying IS DISTINCT FROM v_item.closing_base_minor THEN
     RAISE EXCEPTION 'Cannot reverse FX revaluation after later settlement or valuation activity';
   END IF;
 END LOOP;

 PERFORM set_config('sana.fx_revaluation_reversal','on',true);
 UPDATE sana_obligation o SET open_base_carrying_minor=i.carrying_base_minor,updated_at=now()
  FROM sana_fx_revaluation_item i
 WHERE i.run_id=NEW.original_run_id AND o.id=i.obligation_id AND o.ledger_id=NEW.ledger_id;
 PERFORM set_config('sana.customer_advance_balance','on',true);
 UPDATE sana_customer_advance a SET open_base_carrying_minor=i.carrying_base_minor
  FROM sana_customer_advance_fx_revaluation_item i
 WHERE i.run_id=NEW.original_run_id AND a.id=i.advance_id AND a.ledger_id=NEW.ledger_id;
 RETURN NEW;
END;
$$;

COMMIT;
