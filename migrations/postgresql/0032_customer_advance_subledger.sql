-- Customer advance subledger: every advance is backed by one posted receipt.
BEGIN;
CREATE TABLE IF NOT EXISTS sana_customer_advance (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
    party_id UUID NOT NULL REFERENCES sana_party(id) ON DELETE RESTRICT,
    cash_transaction_id UUID NOT NULL UNIQUE REFERENCES sana_cash_transaction(id) ON DELETE RESTRICT,
    receipt_journal_id UUID NOT NULL REFERENCES sana_journal(id) ON DELETE RESTRICT,
    currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
    amount_minor NUMERIC(20,0) NOT NULL CHECK (amount_minor > 0),
    base_currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
    amount_base_minor NUMERIC(20,0) NOT NULL CHECK (amount_base_minor > 0),
    effective_date DATE NOT NULL,
    idempotency_key VARCHAR(120) NOT NULL,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (ledger_id,idempotency_key),
    UNIQUE (ledger_id,id,party_id,currency)
);
CREATE INDEX IF NOT EXISTS ix_sana_customer_advance_party_balance
 ON sana_customer_advance(ledger_id,party_id,currency,effective_date);

CREATE OR REPLACE FUNCTION sana_validate_customer_advance_receipt()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_cash_ledger UUID; v_cash_party UUID; v_cash_amount NUMERIC(20,0);
  v_cash_currency CHAR(3); v_cash_direction CHAR(1); v_cash_status VARCHAR(16);
  v_cash_journal UUID; v_journal_status VARCHAR(16); v_journal_ledger UUID;
  v_party_business UUID; v_ledger_business UUID; v_base CHAR(3); v_advance_account UUID;
BEGIN
  SELECT ledger_id,counterparty_party_id,amount_minor,currency,direction,status,journal_id
    INTO v_cash_ledger,v_cash_party,v_cash_amount,v_cash_currency,v_cash_direction,v_cash_status,v_cash_journal
    FROM sana_cash_transaction WHERE id=NEW.cash_transaction_id FOR KEY SHARE;
  IF NOT FOUND OR v_cash_ledger<>NEW.ledger_id OR v_cash_party<>NEW.party_id
     OR v_cash_amount<>NEW.amount_minor OR v_cash_currency<>NEW.currency
     OR v_cash_direction<>'I' OR v_cash_status<>'confirmed'
     OR v_cash_journal<>NEW.receipt_journal_id THEN
    RAISE EXCEPTION 'Customer advance must match a confirmed customer receipt and its journal';
  END IF;
  SELECT status,ledger_id INTO v_journal_status,v_journal_ledger
    FROM sana_journal WHERE id=NEW.receipt_journal_id FOR KEY SHARE;
  IF v_journal_status<>'posted' OR v_journal_ledger<>NEW.ledger_id THEN
    RAISE EXCEPTION 'Customer advance receipt journal must be posted in the same ledger';
  END IF;
  SELECT account_id INTO v_advance_account FROM sana_ledger_account_mapping
    WHERE ledger_id=NEW.ledger_id AND mapping_code='customer_advances';
  IF v_advance_account IS NULL OR NOT EXISTS (
      SELECT 1 FROM sana_journal_line jl
       WHERE jl.journal_id=NEW.receipt_journal_id AND jl.account_id=v_advance_account
         AND jl.party_id=NEW.party_id AND jl.currency=NEW.currency
         AND jl.credit_minor=NEW.amount_minor AND jl.debit_minor=0
         AND jl.base_credit_minor=NEW.amount_base_minor AND jl.base_debit_minor=0
  ) THEN
    RAISE EXCEPTION 'Advance receipt journal must credit the mapped customer advances liability for this customer';
  END IF;
  SELECT business_instance_id INTO v_party_business FROM sana_party
    WHERE id=NEW.party_id AND is_active=true;
  SELECT business_instance_id,base_currency INTO v_ledger_business,v_base
    FROM sana_ledger WHERE id=NEW.ledger_id AND status='open';
  IF v_party_business IS NULL OR v_party_business<>v_ledger_business
     OR NEW.base_currency<>v_base THEN
    RAISE EXCEPTION 'Customer advance party and base currency must match the open ledger';
  END IF;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS sana_customer_advance_receipt_guard ON sana_customer_advance;
CREATE TRIGGER sana_customer_advance_receipt_guard
 BEFORE INSERT ON sana_customer_advance
 FOR EACH ROW EXECUTE FUNCTION sana_validate_customer_advance_receipt();

CREATE OR REPLACE FUNCTION sana_reject_customer_advance_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Customer advance receipts are immutable; use append-only application and reversal records';
END;
$$;
DROP TRIGGER IF EXISTS sana_customer_advance_immutable ON sana_customer_advance;
CREATE TRIGGER sana_customer_advance_immutable
 BEFORE UPDATE OR DELETE ON sana_customer_advance
 FOR EACH ROW EXECUTE FUNCTION sana_reject_customer_advance_mutation();
COMMIT;
