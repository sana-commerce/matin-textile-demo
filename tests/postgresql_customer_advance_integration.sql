-- Customer advance receipt integrity: a receipt must be backed by a posted liability journal.
DO $$
DECLARE
  v_business UUID := gen_random_uuid();
  v_ledger UUID;
  v_period UUID;
  v_cash_gl UUID;
  v_advance_gl UUID;
  v_financial UUID;
  v_party UUID;
  v_journal UUID;
  v_cash UUID;
  v_advance UUID;
  v_blocked BOOLEAN;
BEGIN
  INSERT INTO sana_business_instance(id,code,display_name,base_currency)
  VALUES (v_business,'IT-ADV-'||replace(gen_random_uuid()::text,'-',''),
          'Customer Advance Integration','IRR');
  INSERT INTO sana_ledger(business_instance_id,code,name,base_currency,fiscal_year_label)
  VALUES (v_business,'ADV-LEDGER','Advance Test Ledger','IRR','1405')
  RETURNING id INTO v_ledger;
  INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
  VALUES (v_ledger,'1000','Bank','asset','D') RETURNING id INTO v_cash_gl;
  INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance,is_control)
  VALUES (v_ledger,'2200','Customer Advances','liability','C',true) RETURNING id INTO v_advance_gl;
  INSERT INTO sana_ledger_account_mapping(ledger_id,mapping_code,account_id)
  VALUES (v_ledger,'customer_advances',v_advance_gl);
  INSERT INTO sana_fiscal_period(ledger_id,code,starts_on,ends_on)
  VALUES (v_ledger,'1405-01','2026-03-21','2027-03-20') RETURNING id INTO v_period;
  INSERT INTO sana_financial_account(ledger_id,code,title,account_kind,gl_account_id,currency)
  VALUES (v_ledger,'BANK','Test Bank','bank',v_cash_gl,'IRR') RETURNING id INTO v_financial;
  INSERT INTO sana_party(business_instance_id,party_kind,display_name)
  VALUES (v_business,'organization','Advance Customer') RETURNING id INTO v_party;

  INSERT INTO sana_journal(ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
      source_type,description,status,idempotency_key)
  VALUES (v_ledger,v_period,1,'2026-11-29','treasury','cash_transaction',
      'Customer advance receipt','draft','it-advance-journal')
  RETURNING id INTO v_journal;
  INSERT INTO sana_journal_line(journal_id,line_no,account_id,party_id,currency,
      debit_minor,credit_minor,base_debit_minor,base_credit_minor,exchange_rate)
  VALUES (v_journal,1,v_cash_gl,NULL,'IRR',25000,0,25000,0,1),
         (v_journal,2,v_advance_gl,v_party,'IRR',0,25000,0,25000,1);
  UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_journal;
  INSERT INTO sana_cash_transaction(ledger_id,financial_account_id,direction,amount_minor,
      currency,effective_date,counterparty_party_id,source_module,source_type,status,journal_id,idempotency_key)
  VALUES (v_ledger,v_financial,'I',25000,'IRR','2026-11-29',v_party,'accounting',
      'customer_advance_receipt','confirmed',v_journal,'it-advance-cash')
  RETURNING id INTO v_cash;

  INSERT INTO sana_customer_advance(ledger_id,party_id,cash_transaction_id,receipt_journal_id,
      currency,amount_minor,base_currency,amount_base_minor,effective_date,idempotency_key)
  VALUES (v_ledger,v_party,v_cash,v_journal,'IRR',25000,'IRR',25000,'2026-11-29','it-advance-1')
  RETURNING id INTO v_advance;

  IF NOT EXISTS (SELECT 1 FROM sana_customer_advance
                 WHERE id=v_advance AND ledger_id=v_ledger AND party_id=v_party
                   AND amount_minor=25000) THEN
    RAISE EXCEPTION 'Valid customer advance receipt was not persisted';
  END IF;

  v_blocked := false;
  BEGIN
    UPDATE sana_customer_advance SET amount_minor=1 WHERE id=v_advance;
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Customer advance receipt was mutable';
  END IF;

  v_blocked := false;
  BEGIN
    INSERT INTO sana_customer_advance(ledger_id,party_id,cash_transaction_id,receipt_journal_id,
        currency,amount_minor,base_currency,amount_base_minor,effective_date,idempotency_key)
    VALUES (v_ledger,v_party,v_cash,v_journal,'IRR',24000,'IRR',24000,'2026-11-29','it-advance-bad');
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Mismatched receipt amount was accepted';
  END IF;
  RAISE NOTICE 'SANA customer advance receipt integration tests passed';
END;
$$;
