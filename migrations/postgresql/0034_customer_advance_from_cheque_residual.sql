-- Allow the unapplied portion of a cleared cheque to become a customer advance.
-- The same bank receipt and journal carry both AR allocation and advance liability.
BEGIN;

CREATE OR REPLACE FUNCTION sana_validate_customer_advance_receipt()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_cash_ledger UUID; v_cash_party UUID; v_cash_amount NUMERIC(20,0);
  v_cash_currency CHAR(3); v_cash_direction CHAR(1); v_cash_status VARCHAR(16);
  v_cash_journal UUID; v_cash_source_type VARCHAR(60);
  v_journal_status VARCHAR(16); v_journal_ledger UUID;
  v_party_business UUID; v_ledger_business UUID; v_base CHAR(3); v_advance_account UUID;
BEGIN
  SELECT ledger_id,counterparty_party_id,amount_minor,currency,direction,status,
         journal_id,source_type
    INTO v_cash_ledger,v_cash_party,v_cash_amount,v_cash_currency,v_cash_direction,
         v_cash_status,v_cash_journal,v_cash_source_type
    FROM sana_cash_transaction WHERE id=NEW.cash_transaction_id FOR KEY SHARE;

  IF NOT FOUND OR v_cash_ledger<>NEW.ledger_id OR v_cash_party<>NEW.party_id
     OR v_cash_amount<NEW.amount_minor OR v_cash_currency<>NEW.currency
     OR v_cash_direction<>'I' OR v_cash_status<>'confirmed'
     OR v_cash_journal<>NEW.receipt_journal_id THEN
    RAISE EXCEPTION 'Customer advance must be backed by its confirmed customer receipt and journal';
  END IF;
  IF v_cash_amount>NEW.amount_minor AND v_cash_source_type<>'cheque_clearing' THEN
    RAISE EXCEPTION 'A partial cash receipt can create an advance only through cheque clearing';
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
    RAISE EXCEPTION 'Receipt journal must credit mapped customer advances liability for this customer';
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

COMMIT;
