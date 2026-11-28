-- Foreign-currency customer advance applications and compensating reversals.
BEGIN;

-- Current base carrying value of the unapplied portion; the original receipt
-- amount_base_minor remains an immutable historical snapshot.
ALTER TABLE sana_customer_advance
  ADD COLUMN IF NOT EXISTS open_base_carrying_minor NUMERIC(20,0);
UPDATE sana_customer_advance
   SET open_base_carrying_minor=amount_base_minor
 WHERE open_base_carrying_minor IS NULL;
ALTER TABLE sana_customer_advance
  ALTER COLUMN open_base_carrying_minor SET NOT NULL;
DO $mig$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname='sana_customer_advance_open_base_nonnegative') THEN
    ALTER TABLE sana_customer_advance
      ADD CONSTRAINT sana_customer_advance_open_base_nonnegative
      CHECK (open_base_carrying_minor>=0);
  END IF;
END;
$mig$;

CREATE OR REPLACE FUNCTION sana_initialize_customer_advance_open_carrying()
RETURNS trigger LANGUAGE plpgsql AS $init$
BEGIN
  IF NEW.open_base_carrying_minor IS NULL THEN
    NEW.open_base_carrying_minor:=NEW.amount_base_minor;
  END IF;
  RETURN NEW;
END;
$init$;
DROP TRIGGER IF EXISTS aaa_sana_customer_advance_open_carrying_init ON sana_customer_advance;
CREATE TRIGGER aaa_sana_customer_advance_open_carrying_init
 BEFORE INSERT ON sana_customer_advance
 FOR EACH ROW EXECUTE FUNCTION sana_initialize_customer_advance_open_carrying();

CREATE TABLE IF NOT EXISTS sana_customer_advance_fx_application (
  id UUID PRIMARY KEY,
  ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
  advance_id UUID NOT NULL,
  obligation_id UUID NOT NULL REFERENCES sana_obligation(id) ON DELETE RESTRICT,
  party_id UUID NOT NULL REFERENCES sana_party(id) ON DELETE RESTRICT,
  journal_id UUID NOT NULL UNIQUE REFERENCES sana_journal(id) ON DELETE RESTRICT,
  currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
  base_currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
  amount_minor NUMERIC(20,0) NOT NULL CHECK (amount_minor>0),
  advance_base_released_minor NUMERIC(20,0) NOT NULL CHECK (advance_base_released_minor>0),
  receivable_base_settled_minor NUMERIC(20,0) NOT NULL CHECK (receivable_base_settled_minor>0),
  realized_gain_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (realized_gain_minor>=0),
  realized_loss_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (realized_loss_minor>=0),
  advance_exchange_rate_id UUID NOT NULL REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
  advance_exchange_rate NUMERIC(30,12) NOT NULL CHECK (advance_exchange_rate>0),
  receivable_exchange_rate_id UUID NOT NULL REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
  receivable_exchange_rate NUMERIC(30,12) NOT NULL CHECK (receivable_exchange_rate>0),
  advance_rounding_mode VARCHAR(24) NOT NULL CHECK (advance_rounding_mode IN ('ROUND_HALF_UP','ROUND_HALF_EVEN','ROUND_DOWN')),
  receivable_rounding_mode VARCHAR(24) NOT NULL CHECK (receivable_rounding_mode IN ('ROUND_HALF_UP','ROUND_HALF_EVEN','ROUND_DOWN')),
  effective_date DATE NOT NULL,
  idempotency_key VARCHAR(120) NOT NULL,
  created_by UUID,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (ledger_id,idempotency_key),
  CONSTRAINT fk_sana_advance_fx_application_receipt
    FOREIGN KEY (ledger_id,advance_id,party_id,currency)
    REFERENCES sana_customer_advance(ledger_id,id,party_id,currency) ON DELETE RESTRICT,
  CHECK (NOT (realized_gain_minor>0 AND realized_loss_minor>0)),
  CHECK (
    (advance_base_released_minor>receivable_base_settled_minor
      AND realized_gain_minor=advance_base_released_minor-receivable_base_settled_minor
      AND realized_loss_minor=0)
    OR
    (advance_base_released_minor<receivable_base_settled_minor
      AND realized_loss_minor=receivable_base_settled_minor-advance_base_released_minor
      AND realized_gain_minor=0)
    OR
    (advance_base_released_minor=receivable_base_settled_minor
      AND realized_gain_minor=0 AND realized_loss_minor=0)
  )
);
CREATE INDEX IF NOT EXISTS ix_sana_customer_advance_fx_application_advance
 ON sana_customer_advance_fx_application(ledger_id,advance_id,effective_date);
CREATE INDEX IF NOT EXISTS ix_sana_customer_advance_fx_application_obligation
 ON sana_customer_advance_fx_application(ledger_id,obligation_id,effective_date);

CREATE TABLE IF NOT EXISTS sana_customer_advance_fx_application_reversal (
  id UUID PRIMARY KEY,
  ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
  application_id UUID NOT NULL REFERENCES sana_customer_advance_fx_application(id) ON DELETE RESTRICT,
  advance_id UUID NOT NULL REFERENCES sana_customer_advance(id) ON DELETE RESTRICT,
  obligation_id UUID NOT NULL REFERENCES sana_obligation(id) ON DELETE RESTRICT,
  party_id UUID NOT NULL REFERENCES sana_party(id) ON DELETE RESTRICT,
  journal_id UUID NOT NULL UNIQUE REFERENCES sana_journal(id) ON DELETE RESTRICT,
  currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
  amount_minor NUMERIC(20,0) NOT NULL CHECK (amount_minor>0),
  advance_base_released_minor NUMERIC(20,0) NOT NULL CHECK (advance_base_released_minor>0),
  receivable_base_settled_minor NUMERIC(20,0) NOT NULL CHECK (receivable_base_settled_minor>0),
  realized_gain_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (realized_gain_minor>=0),
  realized_loss_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (realized_loss_minor>=0),
  effective_date DATE NOT NULL,
  reason TEXT NOT NULL CHECK (length(trim(reason))>0),
  idempotency_key VARCHAR(120) NOT NULL,
  created_by UUID,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (ledger_id,idempotency_key),
  CHECK (NOT (realized_gain_minor>0 AND realized_loss_minor>0))
);
CREATE INDEX IF NOT EXISTS ix_sana_customer_advance_fx_reversal_application
 ON sana_customer_advance_fx_application_reversal(ledger_id,application_id,effective_date);

CREATE OR REPLACE FUNCTION sana_apply_customer_advance_fx_application()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_ledger_status VARCHAR(16); v_base CHAR(3);
  v_advance_party UUID; v_advance_currency CHAR(3); v_advance_amount NUMERIC(20,0);
  v_advance_base NUMERIC(20,0); v_advance_open_base NUMERIC(20,0); v_advance_base_currency CHAR(3); v_advance_date DATE;
  v_advance_rate_id UUID; v_advance_rate NUMERIC(30,12); v_advance_rounding VARCHAR(24);
  v_obligation_party UUID; v_direction VARCHAR(12); v_currency CHAR(3);
  v_obligation_amount NUMERIC(20,0); v_settled NUMERIC(20,0); v_status VARCHAR(20);
  v_obligation_base CHAR(3); v_open_base NUMERIC(20,0); v_obligation_date DATE;
  v_obligation_rate_id UUID; v_obligation_rate NUMERIC(30,12); v_obligation_rounding VARCHAR(24);
  v_applied_native NUMERIC(20,0); v_released_base NUMERIC(20,0); v_open_native NUMERIC(20,0);
  v_expected_advance_base NUMERIC(20,0); v_expected_receivable_base NUMERIC(20,0);
  v_difference NUMERIC(20,0);
  v_advance_account UUID; v_ar_account UUID; v_gain_account UUID; v_loss_account UUID;
  v_journal_status VARCHAR(16); v_journal_ledger UUID; v_source_module VARCHAR(40); v_source_type VARCHAR(60);
  v_source_id UUID; v_period UUID; v_journal_date DATE; v_period_status VARCHAR(16);
  v_period_start DATE; v_period_end DATE; v_line_count INTEGER; v_expected_lines INTEGER;
BEGIN
  -- Preserve the global lock order: fiscal period, ledger, advance receipt, obligation.
  SELECT fiscal_period_id INTO v_period FROM sana_journal WHERE id=NEW.journal_id;
  IF NOT FOUND OR v_period IS NULL THEN
    RAISE EXCEPTION 'FX advance journal must exist before its subledger row';
  END IF;
  SELECT status,starts_on,ends_on
    INTO v_period_status,v_period_start,v_period_end
    FROM sana_fiscal_period
   WHERE id=v_period AND ledger_id=NEW.ledger_id FOR UPDATE;
  IF NOT FOUND OR v_period_status<>'open'
     OR NEW.effective_date NOT BETWEEN v_period_start AND v_period_end THEN
    RAISE EXCEPTION 'FX advance operation requires an open fiscal period covering its date';
  END IF;
  SELECT status,base_currency INTO v_ledger_status,v_base
    FROM sana_ledger WHERE id=NEW.ledger_id FOR UPDATE;
  IF NOT FOUND OR v_ledger_status<>'open' OR NEW.base_currency<>v_base
     OR NEW.currency=v_base THEN
    RAISE EXCEPTION 'FX advance application requires an open ledger and foreign-currency receipt';
  END IF;

  SELECT party_id,currency,amount_minor,amount_base_minor,open_base_carrying_minor,base_currency,effective_date,
         exchange_rate_id,exchange_rate,rounding_mode
    INTO v_advance_party,v_advance_currency,v_advance_amount,v_advance_base,
         v_advance_open_base,v_advance_base_currency,v_advance_date,v_advance_rate_id,v_advance_rate,v_advance_rounding
    FROM sana_customer_advance
   WHERE id=NEW.advance_id AND ledger_id=NEW.ledger_id FOR UPDATE;
  IF NOT FOUND OR v_advance_party<>NEW.party_id OR v_advance_currency<>NEW.currency
     OR v_advance_base_currency<>v_base OR v_advance_rate_id IS NULL
     OR v_advance_rate IS NULL OR v_advance_rounding IS NULL THEN
    RAISE EXCEPTION 'FX application receipt snapshot is incomplete or mismatched';
  END IF;
  IF NEW.advance_exchange_rate_id<>v_advance_rate_id
     OR NEW.advance_exchange_rate<>v_advance_rate
     OR NEW.advance_rounding_mode<>v_advance_rounding THEN
    RAISE EXCEPTION 'FX application must preserve the original advance receipt rate snapshot';
  END IF;

  SELECT party_id,direction,currency,amount_minor,settled_minor,status,issue_date,
         base_currency,open_base_carrying_minor,exchange_rate_id,exchange_rate,fx_rounding_mode
    INTO v_obligation_party,v_direction,v_currency,v_obligation_amount,v_settled,v_status,v_obligation_date,
         v_obligation_base,v_open_base,v_obligation_rate_id,v_obligation_rate,v_obligation_rounding
    FROM sana_obligation WHERE id=NEW.obligation_id AND ledger_id=NEW.ledger_id FOR UPDATE;
  IF NOT FOUND OR v_obligation_party<>NEW.party_id OR v_direction<>'receivable'
     OR v_currency<>NEW.currency OR v_status NOT IN ('open','partially_settled')
     OR v_obligation_base<>v_base OR v_open_base IS NULL
     OR v_obligation_rate_id IS NULL OR v_obligation_rate IS NULL
     OR v_obligation_rounding IS NULL OR v_obligation_rounding NOT IN ('ROUND_HALF_UP','ROUND_HALF_EVEN','ROUND_DOWN') THEN
    RAISE EXCEPTION 'FX application requires an open same-customer foreign-currency receivable with a complete carrying snapshot';
  END IF;
  IF NEW.effective_date<v_advance_date OR NEW.effective_date<v_obligation_date THEN
    RAISE EXCEPTION 'FX advance application date cannot precede the advance receipt or receivable issue date';
  END IF;
  IF NEW.receivable_exchange_rate_id<>v_obligation_rate_id
     OR NEW.receivable_exchange_rate<>v_obligation_rate
     OR NEW.receivable_rounding_mode<>v_obligation_rounding THEN
    RAISE EXCEPTION 'FX application must preserve the original receivable rate and rounding snapshot';
  END IF;

  SELECT
    COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application
               WHERE advance_id=NEW.advance_id),0)
      - COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application_reversal
                   WHERE advance_id=NEW.advance_id),0),
    COALESCE((SELECT SUM(advance_base_released_minor) FROM sana_customer_advance_fx_application
               WHERE advance_id=NEW.advance_id),0)
      - COALESCE((SELECT SUM(advance_base_released_minor) FROM sana_customer_advance_fx_application_reversal
                   WHERE advance_id=NEW.advance_id),0)
    INTO v_applied_native,v_released_base;

  v_open_native:=v_advance_amount-v_applied_native;
  IF NEW.amount_minor>v_open_native THEN
    RAISE EXCEPTION 'FX application exceeds available advance';
  END IF;
  v_open_native:=v_obligation_amount-v_settled;
  IF NEW.amount_minor>v_open_native THEN
    RAISE EXCEPTION 'FX application exceeds open receivable';
  END IF;
  IF NEW.amount_minor=v_advance_amount-v_applied_native THEN
    v_expected_advance_base:=v_advance_open_base;
  ELSE
    v_expected_advance_base:=sana_round_fx_minor(
      v_advance_open_base*NEW.amount_minor/(v_advance_amount-v_applied_native),
      v_advance_rounding);
  END IF;
  IF NEW.amount_minor=v_open_native THEN
    v_expected_receivable_base:=v_open_base;
  ELSE
    v_expected_receivable_base:=sana_round_fx_minor(
      v_open_base*NEW.amount_minor/v_open_native,v_obligation_rounding);
  END IF;
  IF v_expected_advance_base<=0 OR v_expected_receivable_base<=0
     OR NEW.advance_base_released_minor<>v_expected_advance_base
     OR NEW.receivable_base_settled_minor<>v_expected_receivable_base THEN
    RAISE EXCEPTION 'FX application carrying amounts do not match current advance and receivable snapshots';
  END IF;
  v_difference:=v_expected_advance_base-v_expected_receivable_base;
  IF NEW.realized_gain_minor<>GREATEST(v_difference,0)
     OR NEW.realized_loss_minor<>GREATEST(-v_difference,0) THEN
    RAISE EXCEPTION 'FX application realized gain/loss does not match carrying-value difference';
  END IF;

  SELECT account_id INTO v_advance_account FROM sana_ledger_account_mapping
   WHERE ledger_id=NEW.ledger_id AND mapping_code='customer_advances';
  SELECT account_id INTO v_ar_account FROM sana_ledger_account_mapping
   WHERE ledger_id=NEW.ledger_id AND mapping_code='accounts_receivable';
  SELECT account_id INTO v_gain_account FROM sana_ledger_account_mapping
   WHERE ledger_id=NEW.ledger_id AND mapping_code='fx_realized_gain';
  SELECT account_id INTO v_loss_account FROM sana_ledger_account_mapping
   WHERE ledger_id=NEW.ledger_id AND mapping_code='fx_realized_loss';
  IF v_advance_account IS NULL OR v_ar_account IS NULL
     OR (v_difference>0 AND v_gain_account IS NULL)
     OR (v_difference<0 AND v_loss_account IS NULL) THEN
    RAISE EXCEPTION 'Required customer advance, AR, and realized FX mappings are missing';
  END IF;

  SELECT status,ledger_id,source_module,source_type,source_id,fiscal_period_id,journal_date
    INTO v_journal_status,v_journal_ledger,v_source_module,v_source_type,v_source_id,v_period,v_journal_date
    FROM sana_journal WHERE id=NEW.journal_id FOR KEY SHARE;
  SELECT status,starts_on,ends_on INTO v_period_status,v_period_start,v_period_end
    FROM sana_fiscal_period WHERE id=v_period AND ledger_id=NEW.ledger_id FOR KEY SHARE;
  SELECT COUNT(*) INTO v_line_count FROM sana_journal_line WHERE journal_id=NEW.journal_id;
  v_expected_lines:=2+CASE WHEN v_difference=0 THEN 0 ELSE 1 END;
  IF v_journal_status IS DISTINCT FROM 'posted' OR v_journal_ledger IS DISTINCT FROM NEW.ledger_id
     OR v_source_module IS DISTINCT FROM 'accounting'
     OR v_source_type IS DISTINCT FROM 'customer_advance_fx_application'
     OR v_source_id IS DISTINCT FROM NEW.id OR v_journal_date IS DISTINCT FROM NEW.effective_date
     OR v_period_status IS DISTINCT FROM 'open'
     OR NEW.effective_date NOT BETWEEN v_period_start AND v_period_end
     OR v_line_count<>v_expected_lines THEN
    RAISE EXCEPTION 'FX advance application must reference its complete posted journal in an open fiscal period';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM sana_journal_line WHERE journal_id=NEW.journal_id
      AND account_id=v_advance_account AND party_id=NEW.party_id AND currency=NEW.currency
      AND debit_minor=NEW.amount_minor AND credit_minor=0
      AND base_debit_minor=NEW.advance_base_released_minor AND base_credit_minor=0
      AND exchange_rate=NEW.advance_exchange_rate
  ) OR NOT EXISTS (
    SELECT 1 FROM sana_journal_line WHERE journal_id=NEW.journal_id
      AND account_id=v_ar_account AND party_id=NEW.party_id AND currency=NEW.currency
      AND credit_minor=NEW.amount_minor AND debit_minor=0
      AND base_credit_minor=NEW.receivable_base_settled_minor AND base_debit_minor=0
      AND exchange_rate=NEW.receivable_exchange_rate
  ) THEN
    RAISE EXCEPTION 'FX advance application journal primary lines do not match the subledger snapshot';
  END IF;
  IF v_difference>0 AND NOT EXISTS (
    SELECT 1 FROM sana_journal_line WHERE journal_id=NEW.journal_id
      AND account_id=v_gain_account AND party_id IS NULL AND currency=v_base
      AND credit_minor=NEW.realized_gain_minor AND debit_minor=0
      AND base_credit_minor=NEW.realized_gain_minor AND base_debit_minor=0
  ) THEN RAISE EXCEPTION 'FX advance application gain line is missing or invalid'; END IF;
  IF v_difference<0 AND NOT EXISTS (
    SELECT 1 FROM sana_journal_line WHERE journal_id=NEW.journal_id
      AND account_id=v_loss_account AND party_id IS NULL AND currency=v_base
      AND debit_minor=NEW.realized_loss_minor AND credit_minor=0
      AND base_debit_minor=NEW.realized_loss_minor AND base_credit_minor=0
  ) THEN RAISE EXCEPTION 'FX advance application loss line is missing or invalid'; END IF;

  PERFORM set_config('sana.customer_advance_balance','on',true);
  UPDATE sana_customer_advance
     SET open_base_carrying_minor=open_base_carrying_minor-NEW.advance_base_released_minor
   WHERE id=NEW.advance_id AND ledger_id=NEW.ledger_id
     AND open_base_carrying_minor>=NEW.advance_base_released_minor;
  IF NOT FOUND THEN RAISE EXCEPTION 'FX advance carrying balance is insufficient'; END IF;
  PERFORM set_config('sana.customer_advance_balance','on',true);
  UPDATE sana_customer_advance
     SET open_base_carrying_minor=open_base_carrying_minor+NEW.advance_base_released_minor
   WHERE id=NEW.advance_id AND ledger_id=NEW.ledger_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'FX advance carrying balance could not be restored'; END IF;
  PERFORM set_config('sana.obligation_settlement','on',true);
  PERFORM set_config('sana.fx_settlement','on',true);
  UPDATE sana_obligation
     SET settled_minor=settled_minor+NEW.amount_minor,
         settled_base_minor=settled_base_minor+NEW.receivable_base_settled_minor,
         open_base_carrying_minor=open_base_carrying_minor-NEW.receivable_base_settled_minor,
         status=CASE WHEN settled_minor+NEW.amount_minor=amount_minor
                     THEN 'settled' ELSE 'partially_settled' END,
         updated_at=now()
   WHERE id=NEW.obligation_id;
  RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION sana_apply_customer_advance_fx_application_reversal()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_app_ledger UUID; v_app_advance UUID; v_app_obligation UUID; v_app_party UUID;
  v_app_currency CHAR(3); v_app_amount NUMERIC(20,0); v_app_effective_date DATE;
  v_app_advance_base NUMERIC(20,0); v_app_ar_base NUMERIC(20,0);
  v_app_advance_rate NUMERIC(30,12); v_app_receivable_rate NUMERIC(30,12);
  v_app_gain NUMERIC(20,0); v_app_loss NUMERIC(20,0);
  v_advance_rounding VARCHAR(24); v_receivable_rounding VARCHAR(24); v_native_reversed NUMERIC(20,0);
  v_advance_base_reversed NUMERIC(20,0); v_ar_base_reversed NUMERIC(20,0);
  v_gain_reversed NUMERIC(20,0); v_loss_reversed NUMERIC(20,0);
  v_ledger_status VARCHAR(16); v_base CHAR(3);
  v_settled NUMERIC(20,0); v_settled_base NUMERIC(20,0);
  v_open_base NUMERIC(20,0); v_obligation_status VARCHAR(20);
  v_advance_account UUID; v_ar_account UUID; v_gain_account UUID; v_loss_account UUID;
  v_journal_status VARCHAR(16); v_journal_ledger UUID; v_source_module VARCHAR(40); v_source_type VARCHAR(60);
  v_source_id UUID; v_period UUID; v_journal_date DATE; v_period_status VARCHAR(16);
  v_period_start DATE; v_period_end DATE; v_line_count INTEGER; v_expected_lines INTEGER;
BEGIN
  SELECT status,base_currency INTO v_ledger_status,v_base
    FROM sana_ledger WHERE id=NEW.ledger_id FOR UPDATE;
  IF NOT FOUND OR v_ledger_status<>'open' THEN
    RAISE EXCEPTION 'FX advance reversal requires an open ledger';
  END IF;
  PERFORM 1 FROM sana_customer_advance
   WHERE id=NEW.advance_id AND ledger_id=NEW.ledger_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'FX advance reversal receipt is missing'; END IF;
  SELECT ledger_id,advance_id,obligation_id,party_id,currency,amount_minor,
         advance_base_released_minor,receivable_base_settled_minor,
         realized_gain_minor,realized_loss_minor,advance_rounding_mode,receivable_rounding_mode,
         advance_exchange_rate,receivable_exchange_rate,effective_date
    INTO v_app_ledger,v_app_advance,v_app_obligation,v_app_party,v_app_currency,v_app_amount,
         v_app_advance_base,v_app_ar_base,v_app_gain,v_app_loss,v_advance_rounding,v_receivable_rounding,
         v_app_advance_rate,v_app_receivable_rate,v_app_effective_date
    FROM sana_customer_advance_fx_application WHERE id=NEW.application_id FOR UPDATE;
  IF NOT FOUND OR v_app_ledger<>NEW.ledger_id OR v_app_advance<>NEW.advance_id
     OR v_app_obligation<>NEW.obligation_id OR v_app_party<>NEW.party_id
     OR v_app_currency<>NEW.currency OR v_base=NEW.currency THEN
    RAISE EXCEPTION 'FX advance reversal does not match its original application';
  END IF;

  SELECT COALESCE(SUM(amount_minor),0),
         COALESCE(SUM(advance_base_released_minor),0),
         COALESCE(SUM(receivable_base_settled_minor),0),
         COALESCE(SUM(realized_gain_minor),0),
         COALESCE(SUM(realized_loss_minor),0)
    INTO v_native_reversed,v_advance_base_reversed,v_ar_base_reversed,
         v_gain_reversed,v_loss_reversed
    FROM sana_customer_advance_fx_application_reversal
   WHERE application_id=NEW.application_id;
  IF NEW.effective_date<v_app_effective_date THEN
    RAISE EXCEPTION 'FX advance reversal date cannot precede its original application';
  END IF;
  IF v_native_reversed+NEW.amount_minor>v_app_amount THEN
    RAISE EXCEPTION 'Cumulative FX advance reversals exceed the original application';
  END IF;
  IF NEW.advance_base_released_minor<>
       sana_round_fx_minor(v_app_advance_base*(v_native_reversed+NEW.amount_minor)/v_app_amount,v_advance_rounding)-v_advance_base_reversed
     OR NEW.receivable_base_settled_minor<>
       sana_round_fx_minor(v_app_ar_base*(v_native_reversed+NEW.amount_minor)/v_app_amount,v_receivable_rounding)-v_ar_base_reversed
     OR NEW.realized_gain_minor<>
       sana_round_fx_minor(v_app_gain*(v_native_reversed+NEW.amount_minor)/v_app_amount,v_advance_rounding)-v_gain_reversed
     OR NEW.realized_loss_minor<>
       sana_round_fx_minor(v_app_loss*(v_native_reversed+NEW.amount_minor)/v_app_amount,v_advance_rounding)-v_loss_reversed THEN
    RAISE EXCEPTION 'FX advance reversal components do not match cumulative proportional reversal';
  END IF;
  IF NEW.advance_base_released_minor<=0 OR NEW.receivable_base_settled_minor<=0 THEN
    RAISE EXCEPTION 'FX advance reversal carrying amounts must be positive';
  END IF;

  SELECT settled_minor,settled_base_minor,open_base_carrying_minor,status
    INTO v_settled,v_settled_base,v_open_base,v_obligation_status
    FROM sana_obligation WHERE id=NEW.obligation_id AND ledger_id=NEW.ledger_id FOR UPDATE;
  IF NOT FOUND OR v_obligation_status NOT IN ('open','partially_settled','settled')
     OR v_settled<NEW.amount_minor OR v_settled_base<NEW.receivable_base_settled_minor
     OR v_open_base IS NULL THEN
    RAISE EXCEPTION 'FX advance reversal exceeds current settled receivable balance';
  END IF;
  SELECT account_id INTO v_advance_account FROM sana_ledger_account_mapping
   WHERE ledger_id=NEW.ledger_id AND mapping_code='customer_advances';
  SELECT account_id INTO v_ar_account FROM sana_ledger_account_mapping
   WHERE ledger_id=NEW.ledger_id AND mapping_code='accounts_receivable';
  SELECT account_id INTO v_gain_account FROM sana_ledger_account_mapping
   WHERE ledger_id=NEW.ledger_id AND mapping_code='fx_realized_gain';
  SELECT account_id INTO v_loss_account FROM sana_ledger_account_mapping
   WHERE ledger_id=NEW.ledger_id AND mapping_code='fx_realized_loss';
  IF v_advance_account IS NULL OR v_ar_account IS NULL
     OR (NEW.realized_gain_minor>0 AND v_gain_account IS NULL)
     OR (NEW.realized_loss_minor>0 AND v_loss_account IS NULL) THEN
    RAISE EXCEPTION 'Required FX advance reversal account mappings are missing';
  END IF;

  SELECT status,ledger_id,source_module,source_type,source_id,fiscal_period_id,journal_date
    INTO v_journal_status,v_journal_ledger,v_source_module,v_source_type,v_source_id,v_period,v_journal_date
    FROM sana_journal WHERE id=NEW.journal_id FOR KEY SHARE;
  SELECT status,starts_on,ends_on INTO v_period_status,v_period_start,v_period_end
    FROM sana_fiscal_period WHERE id=v_period AND ledger_id=NEW.ledger_id FOR KEY SHARE;
  SELECT COUNT(*) INTO v_line_count FROM sana_journal_line WHERE journal_id=NEW.journal_id;
  v_expected_lines:=2+CASE WHEN NEW.realized_gain_minor+NEW.realized_loss_minor=0 THEN 0 ELSE 1 END;
  IF v_journal_status IS DISTINCT FROM 'posted' OR v_journal_ledger IS DISTINCT FROM NEW.ledger_id
     OR v_source_module IS DISTINCT FROM 'accounting'
     OR v_source_type IS DISTINCT FROM 'customer_advance_fx_application_reversal'
     OR v_source_id IS DISTINCT FROM NEW.id OR v_journal_date IS DISTINCT FROM NEW.effective_date
     OR v_period_status IS DISTINCT FROM 'open'
     OR NEW.effective_date NOT BETWEEN v_period_start AND v_period_end
     OR v_line_count<>v_expected_lines THEN
    RAISE EXCEPTION 'FX advance reversal must reference its posted journal in an open fiscal period';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM sana_journal_line WHERE journal_id=NEW.journal_id
      AND account_id=v_ar_account AND party_id=NEW.party_id AND currency=NEW.currency
      AND debit_minor=NEW.amount_minor AND credit_minor=0
      AND base_debit_minor=NEW.receivable_base_settled_minor AND base_credit_minor=0
      AND exchange_rate=v_app_receivable_rate
  ) OR NOT EXISTS (
    SELECT 1 FROM sana_journal_line WHERE journal_id=NEW.journal_id
      AND account_id=v_advance_account AND party_id=NEW.party_id AND currency=NEW.currency
      AND credit_minor=NEW.amount_minor AND debit_minor=0
      AND base_credit_minor=NEW.advance_base_released_minor AND base_debit_minor=0
      AND exchange_rate=v_app_advance_rate
  ) THEN
    RAISE EXCEPTION 'FX advance reversal primary journal lines do not match its subledger snapshot';
  END IF;
  IF NEW.realized_gain_minor>0 AND NOT EXISTS (
    SELECT 1 FROM sana_journal_line WHERE journal_id=NEW.journal_id
      AND account_id=v_gain_account AND party_id IS NULL AND currency=v_base
      AND debit_minor=NEW.realized_gain_minor AND credit_minor=0
      AND base_debit_minor=NEW.realized_gain_minor AND base_credit_minor=0
  ) THEN RAISE EXCEPTION 'FX advance reversal gain line is missing or invalid'; END IF;
  IF NEW.realized_loss_minor>0 AND NOT EXISTS (
    SELECT 1 FROM sana_journal_line WHERE journal_id=NEW.journal_id
      AND account_id=v_loss_account AND party_id IS NULL AND currency=v_base
      AND credit_minor=NEW.realized_loss_minor AND debit_minor=0
      AND base_credit_minor=NEW.realized_loss_minor AND base_debit_minor=0
  ) THEN RAISE EXCEPTION 'FX advance reversal loss line is missing or invalid'; END IF;

  PERFORM set_config('sana.obligation_settlement','on',true);
  PERFORM set_config('sana.fx_settlement','on',true);
  UPDATE sana_obligation
     SET settled_minor=settled_minor-NEW.amount_minor,
         settled_base_minor=settled_base_minor-NEW.receivable_base_settled_minor,
         open_base_carrying_minor=open_base_carrying_minor+NEW.receivable_base_settled_minor,
         status=CASE WHEN settled_minor-NEW.amount_minor=0 THEN 'open'
                     WHEN settled_minor-NEW.amount_minor=amount_minor THEN 'settled'
                     ELSE 'partially_settled' END,
         updated_at=now()
   WHERE id=NEW.obligation_id;
  RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION sana_reject_customer_advance_mutation()
RETURNS trigger LANGUAGE plpgsql AS $immutable$
BEGIN
  IF (NEW.id,NEW.ledger_id,NEW.party_id,NEW.cash_transaction_id,NEW.receipt_journal_id,
      NEW.currency,NEW.amount_minor,NEW.base_currency,NEW.amount_base_minor,
      NEW.effective_date,NEW.idempotency_key,NEW.created_by,NEW.created_at,
      NEW.exchange_rate_id,NEW.exchange_rate,NEW.rounding_mode,
      NEW.currency_minor_unit_digits,NEW.base_currency_minor_unit_digits)
     IS DISTINCT FROM
     (OLD.id,OLD.ledger_id,OLD.party_id,OLD.cash_transaction_id,OLD.receipt_journal_id,
      OLD.currency,OLD.amount_minor,OLD.base_currency,OLD.amount_base_minor,
      OLD.effective_date,OLD.idempotency_key,OLD.created_by,OLD.created_at,
      OLD.exchange_rate_id,OLD.exchange_rate,OLD.rounding_mode,
      OLD.currency_minor_unit_digits,OLD.base_currency_minor_unit_digits) THEN
    RAISE EXCEPTION 'Customer advance receipt identity and original FX snapshot are immutable';
  END IF;
  IF NEW.open_base_carrying_minor IS DISTINCT FROM OLD.open_base_carrying_minor
     AND current_setting('sana.customer_advance_balance',true) IS DISTINCT FROM 'on' THEN
    RAISE EXCEPTION 'Customer advance carrying balance must change through controlled FX services';
  END IF;
  RETURN NEW;
END;
$immutable$;

CREATE OR REPLACE FUNCTION sana_reject_customer_advance_fx_mutation()
RETURNS trigger LANGUAGE plpgsql AS $fximmutable$
BEGIN RAISE EXCEPTION 'FX customer advance applications and reversals are append-only'; END;
$fximmutable$;
DROP TRIGGER IF EXISTS trg_sana_customer_advance_fx_application
 ON sana_customer_advance_fx_application;
CREATE TRIGGER trg_sana_customer_advance_fx_application
 BEFORE INSERT ON sana_customer_advance_fx_application
 FOR EACH ROW EXECUTE FUNCTION sana_apply_customer_advance_fx_application();
DROP TRIGGER IF EXISTS trg_sana_customer_advance_fx_application_immutable
 ON sana_customer_advance_fx_application;
CREATE TRIGGER trg_sana_customer_advance_fx_application_immutable
 BEFORE UPDATE OR DELETE ON sana_customer_advance_fx_application
 FOR EACH ROW EXECUTE FUNCTION sana_reject_customer_advance_fx_mutation();

DROP TRIGGER IF EXISTS trg_sana_customer_advance_fx_reversal
 ON sana_customer_advance_fx_application_reversal;
CREATE TRIGGER trg_sana_customer_advance_fx_reversal
 BEFORE INSERT ON sana_customer_advance_fx_application_reversal
 FOR EACH ROW EXECUTE FUNCTION sana_apply_customer_advance_fx_application_reversal();
DROP TRIGGER IF EXISTS trg_sana_customer_advance_fx_reversal_immutable
 ON sana_customer_advance_fx_application_reversal;
CREATE TRIGGER trg_sana_customer_advance_fx_reversal_immutable
 BEFORE UPDATE OR DELETE ON sana_customer_advance_fx_application_reversal
 FOR EACH ROW EXECUTE FUNCTION sana_reject_customer_advance_fx_mutation();

COMMIT;
