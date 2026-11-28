-- Customer advance applications: append-only application journal, no cash movement.
BEGIN;

CREATE TABLE IF NOT EXISTS sana_customer_advance_application (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
    advance_id UUID NOT NULL,
    obligation_id UUID NOT NULL REFERENCES sana_obligation(id) ON DELETE RESTRICT,
    party_id UUID NOT NULL REFERENCES sana_party(id) ON DELETE RESTRICT,
    journal_id UUID NOT NULL UNIQUE REFERENCES sana_journal(id) ON DELETE RESTRICT,
    currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
    amount_minor NUMERIC(20,0) NOT NULL CHECK (amount_minor > 0),
    base_amount_minor NUMERIC(20,0) NOT NULL CHECK (base_amount_minor > 0),
    effective_date DATE NOT NULL,
    idempotency_key VARCHAR(120) NOT NULL,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (ledger_id,idempotency_key),
    CONSTRAINT fk_sana_advance_application_receipt
      FOREIGN KEY (ledger_id,advance_id,party_id,currency)
      REFERENCES sana_customer_advance(ledger_id,id,party_id,currency) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS ix_sana_advance_application_advance
 ON sana_customer_advance_application(ledger_id,advance_id,effective_date);
CREATE INDEX IF NOT EXISTS ix_sana_advance_application_party
 ON sana_customer_advance_application(ledger_id,party_id,currency,effective_date);

CREATE OR REPLACE FUNCTION sana_apply_customer_advance_application()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_ledger_status VARCHAR(16); v_base CHAR(3);
  v_advance_amount NUMERIC(20,0); v_advance_base CHAR(3);
  v_obligation_party UUID; v_obligation_direction VARCHAR(12);
  v_obligation_currency CHAR(3); v_obligation_amount NUMERIC(20,0);
  v_obligation_settled NUMERIC(20,0); v_obligation_status VARCHAR(20);
  v_obligation_base CHAR(3); v_obligation_open_base NUMERIC(20,0);
  v_applied NUMERIC(20,0); v_advance_account UUID; v_ar_account UUID;
  v_journal_status VARCHAR(16); v_journal_ledger UUID;
  v_journal_source_type VARCHAR(60); v_journal_source_id UUID;
  v_period UUID; v_journal_date DATE; v_line_count INTEGER; v_period_status VARCHAR(16);
  v_period_start DATE; v_period_end DATE;
BEGIN
  -- Lock fiscal period before ledger and customer-advance rows.
  SELECT fiscal_period_id INTO v_period FROM sana_journal WHERE id=NEW.journal_id;
  IF NOT FOUND OR v_period IS NULL THEN
    RAISE EXCEPTION 'Customer advance event journal must exist before its subledger row';
  END IF;
  SELECT status,starts_on,ends_on INTO v_period_status,v_period_start,v_period_end
    FROM sana_fiscal_period WHERE id=v_period AND ledger_id=NEW.ledger_id FOR UPDATE;
  IF NOT FOUND OR v_period_status<>'open'
     OR NEW.effective_date NOT BETWEEN v_period_start AND v_period_end THEN
    RAISE EXCEPTION 'Customer advance event requires an open fiscal period covering its date';
  END IF;
  SELECT status,base_currency INTO v_ledger_status,v_base
    FROM sana_ledger WHERE id=NEW.ledger_id FOR UPDATE;
  IF NOT FOUND OR v_ledger_status<>'open' THEN
    RAISE EXCEPTION 'Advance application requires an open ledger';
  END IF;
  IF NEW.currency<>v_base OR NEW.base_amount_minor<>NEW.amount_minor THEN
    RAISE EXCEPTION 'This application workflow currently supports ledger base currency only';
  END IF;
  SELECT amount_minor,base_currency INTO v_advance_amount,v_advance_base
    FROM sana_customer_advance
   WHERE id=NEW.advance_id AND ledger_id=NEW.ledger_id
     AND party_id=NEW.party_id AND currency=NEW.currency FOR UPDATE;
  IF NOT FOUND OR v_advance_base<>v_base THEN
    RAISE EXCEPTION 'Advance receipt scope or base currency mismatch';
  END IF;
  SELECT party_id,direction,currency,amount_minor,settled_minor,status,
         base_currency,open_base_carrying_minor
    INTO v_obligation_party,v_obligation_direction,v_obligation_currency,
         v_obligation_amount,v_obligation_settled,v_obligation_status,
         v_obligation_base,v_obligation_open_base
    FROM sana_obligation WHERE id=NEW.obligation_id AND ledger_id=NEW.ledger_id FOR UPDATE;
  IF NOT FOUND OR v_obligation_party<>NEW.party_id
     OR v_obligation_direction<>'receivable' OR v_obligation_currency<>NEW.currency
     OR v_obligation_status NOT IN ('open','partially_settled')
     OR v_obligation_base<>v_base OR v_obligation_open_base IS NULL THEN
    RAISE EXCEPTION 'Application must target an open same-customer base-currency receivable';
  END IF;
  SELECT COALESCE(SUM(amount_minor),0) INTO v_applied
    FROM sana_customer_advance_application WHERE advance_id=NEW.advance_id;
  IF v_applied+NEW.amount_minor>v_advance_amount THEN
    RAISE EXCEPTION 'Applications exceed the remaining customer advance';
  END IF;
  IF v_obligation_settled+NEW.amount_minor>v_obligation_amount
     OR NEW.amount_minor>v_obligation_open_base THEN
    RAISE EXCEPTION 'Application exceeds the remaining receivable';
  END IF;
  SELECT account_id INTO v_advance_account FROM sana_ledger_account_mapping
   WHERE ledger_id=NEW.ledger_id AND mapping_code='customer_advances';
  SELECT account_id INTO v_ar_account FROM sana_ledger_account_mapping
   WHERE ledger_id=NEW.ledger_id AND mapping_code='accounts_receivable';
  IF v_advance_account IS NULL OR v_ar_account IS NULL THEN
    RAISE EXCEPTION 'Customer advance and receivable mappings are required';
  END IF;
  SELECT status,ledger_id,source_type,source_id,fiscal_period_id,journal_date
    INTO v_journal_status,v_journal_ledger,v_journal_source_type,
         v_journal_source_id,v_period,v_journal_date
    FROM sana_journal WHERE id=NEW.journal_id FOR KEY SHARE;
  SELECT status,starts_on,ends_on INTO v_period_status,v_period_start,v_period_end
    FROM sana_fiscal_period WHERE id=v_period AND ledger_id=NEW.ledger_id FOR KEY SHARE;
  SELECT COUNT(*) INTO v_line_count FROM sana_journal_line WHERE journal_id=NEW.journal_id;
  IF v_journal_status IS DISTINCT FROM 'posted'
     OR v_journal_ledger IS DISTINCT FROM NEW.ledger_id
     OR v_journal_source_type IS DISTINCT FROM 'customer_advance_application'
     OR v_journal_source_id IS DISTINCT FROM NEW.id
     OR v_journal_date IS DISTINCT FROM NEW.effective_date
     OR v_period_status IS DISTINCT FROM 'open'
     OR NEW.effective_date NOT BETWEEN v_period_start AND v_period_end
     OR v_line_count<>2 THEN
    RAISE EXCEPTION 'Application must reference its posted journal';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM sana_journal_line
     WHERE journal_id=NEW.journal_id AND account_id=v_advance_account
       AND party_id=NEW.party_id AND currency=NEW.currency
       AND debit_minor=NEW.amount_minor AND credit_minor=0
       AND base_debit_minor=NEW.base_amount_minor AND base_credit_minor=0
  ) OR NOT EXISTS (
    SELECT 1 FROM sana_journal_line
     WHERE journal_id=NEW.journal_id AND account_id=v_ar_account
       AND party_id=NEW.party_id AND currency=NEW.currency
       AND credit_minor=NEW.amount_minor AND debit_minor=0
       AND base_credit_minor=NEW.base_amount_minor AND base_debit_minor=0
  ) THEN
    RAISE EXCEPTION 'Application journal must debit advances and credit AR with customer dimensions';
  END IF;
  PERFORM set_config('sana.customer_advance_balance','on',true);
  UPDATE sana_customer_advance
     SET open_base_carrying_minor=open_base_carrying_minor-NEW.base_amount_minor
   WHERE id=NEW.advance_id AND ledger_id=NEW.ledger_id
     AND open_base_carrying_minor>=NEW.base_amount_minor;
  IF NOT FOUND THEN RAISE EXCEPTION 'Customer advance carrying balance is insufficient'; END IF;
  PERFORM set_config('sana.obligation_settlement','on',true);
  PERFORM set_config('sana.fx_settlement','on',true);
  UPDATE sana_obligation
     SET settled_minor=settled_minor+NEW.amount_minor,
         settled_base_minor=settled_base_minor+NEW.base_amount_minor,
         open_base_carrying_minor=open_base_carrying_minor-NEW.base_amount_minor,
         status=CASE WHEN settled_minor+NEW.amount_minor=amount_minor
                     THEN 'settled' ELSE 'partially_settled' END,
         updated_at=now()
   WHERE id=NEW.obligation_id;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_sana_apply_customer_advance_application
 ON sana_customer_advance_application;
CREATE TRIGGER trg_sana_apply_customer_advance_application
 BEFORE INSERT ON sana_customer_advance_application
 FOR EACH ROW EXECUTE FUNCTION sana_apply_customer_advance_application();

CREATE OR REPLACE FUNCTION sana_reject_customer_advance_application_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Customer advance applications are immutable; use a compensating reversal workflow';
END;
$$;
DROP TRIGGER IF EXISTS trg_sana_customer_advance_application_immutable
 ON sana_customer_advance_application;
CREATE TRIGGER trg_sana_customer_advance_application_immutable
 BEFORE UPDATE OR DELETE ON sana_customer_advance_application
 FOR EACH ROW EXECUTE FUNCTION sana_reject_customer_advance_application_mutation();

COMMIT;
