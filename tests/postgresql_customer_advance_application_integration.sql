-- Customer advance application: liability release against AR, without new cash.
DO $$
DECLARE
  v_business UUID := gen_random_uuid();
  v_ledger UUID; v_period UUID; v_cash_gl UUID; v_advance_gl UUID; v_ar_gl UUID;
  v_financial UUID; v_party UUID; v_receipt_journal UUID; v_cash UUID;
  v_advance UUID; v_obligation UUID; v_app UUID; v_app_journal UUID;
  v_app2 UUID; v_app_journal2 UUID;
  v_app3 UUID;
  v_reversal UUID := gen_random_uuid(); v_reversal_journal UUID;
  v_blocked BOOLEAN;
BEGIN
  INSERT INTO sana_business_instance(id,code,display_name,base_currency)
  VALUES (v_business,'IT-APP-'||replace(gen_random_uuid()::text,'-',''),
          'Advance Application Integration','IRR');
  INSERT INTO sana_business_currency(business_instance_id,currency_code,is_enabled,is_base)
  VALUES (v_business,'IRR',true,true);
  INSERT INTO sana_ledger(business_instance_id,code,name,base_currency,fiscal_year_label)
  VALUES (v_business,'APP-LEDGER','Advance Application Ledger','IRR','1405')
  RETURNING id INTO v_ledger;
  INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
  VALUES (v_ledger,'1000','Bank','asset','D') RETURNING id INTO v_cash_gl;
  INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance,is_control)
  VALUES (v_ledger,'2200','Customer Advances','liability','C',true) RETURNING id INTO v_advance_gl;
  INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance,is_control)
  VALUES (v_ledger,'1100','Accounts Receivable','asset','D',true) RETURNING id INTO v_ar_gl;
  INSERT INTO sana_ledger_account_mapping(ledger_id,mapping_code,account_id)
  VALUES (v_ledger,'customer_advances',v_advance_gl),
         (v_ledger,'accounts_receivable',v_ar_gl);
  INSERT INTO sana_fiscal_period(ledger_id,code,starts_on,ends_on)
  VALUES (v_ledger,'1405-01','2026-03-21','2027-03-20') RETURNING id INTO v_period;
  INSERT INTO sana_financial_account(ledger_id,code,title,account_kind,gl_account_id,currency)
  VALUES (v_ledger,'BANK','Test Bank','bank',v_cash_gl,'IRR') RETURNING id INTO v_financial;
  INSERT INTO sana_party(business_instance_id,party_kind,display_name)
  VALUES (v_business,'organization','Advance Customer') RETURNING id INTO v_party;

  INSERT INTO sana_journal(ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
      source_type,description,status,idempotency_key)
  VALUES (v_ledger,v_period,1,'2026-11-29','treasury','cash_transaction',
      'Advance receipt','draft','it-app-receipt-journal')
  RETURNING id INTO v_receipt_journal;
  INSERT INTO sana_journal_line(journal_id,line_no,account_id,party_id,currency,
      debit_minor,credit_minor,base_debit_minor,base_credit_minor,exchange_rate)
  VALUES (v_receipt_journal,1,v_cash_gl,NULL,'IRR',10000,0,10000,0,1),
         (v_receipt_journal,2,v_advance_gl,v_party,'IRR',0,10000,0,10000,1);
  UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_receipt_journal;
  INSERT INTO sana_cash_transaction(ledger_id,financial_account_id,direction,amount_minor,
      currency,effective_date,counterparty_party_id,source_module,source_type,status,journal_id,idempotency_key)
  VALUES (v_ledger,v_financial,'I',10000,'IRR','2026-11-29',v_party,'accounting',
      'customer_advance_receipt','confirmed',v_receipt_journal,'it-app-receipt-cash')
  RETURNING id INTO v_cash;
  INSERT INTO sana_customer_advance(ledger_id,party_id,cash_transaction_id,receipt_journal_id,
      currency,amount_minor,base_currency,amount_base_minor,effective_date,idempotency_key)
  VALUES (v_ledger,v_party,v_cash,v_receipt_journal,'IRR',10000,'IRR',10000,
          '2026-11-29','it-app-receipt')
  RETURNING id INTO v_advance;

  INSERT INTO sana_obligation(ledger_id,party_id,direction,document_type,description,
      issue_date,currency,amount_minor)
  VALUES (v_ledger,v_party,'receivable','invoice','Test invoice',
      '2026-11-29','IRR',8000)
  RETURNING id INTO v_obligation;

  v_app := gen_random_uuid();
  INSERT INTO sana_journal(ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
      source_type,source_id,description,status,idempotency_key)
  VALUES (v_ledger,v_period,2,'2026-11-29','accounting','customer_advance_application',
      v_app,'Apply customer advance','draft','it-app-journal')
  RETURNING id INTO v_app_journal;
  INSERT INTO sana_journal_line(journal_id,line_no,account_id,party_id,currency,
      debit_minor,credit_minor,base_debit_minor,base_credit_minor,exchange_rate)
  VALUES (v_app_journal,1,v_advance_gl,v_party,'IRR',6000,0,6000,0,1),
         (v_app_journal,2,v_ar_gl,v_party,'IRR',0,6000,0,6000,1);
  UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_app_journal;

  INSERT INTO sana_customer_advance_application(id,ledger_id,advance_id,obligation_id,
      party_id,journal_id,currency,amount_minor,base_amount_minor,effective_date,idempotency_key)
  VALUES (v_app,v_ledger,v_advance,v_obligation,v_party,v_app_journal,'IRR',
      6000,6000,'2026-11-29','it-app-1');

  IF NOT EXISTS (SELECT 1 FROM sana_obligation
      WHERE id=v_obligation AND settled_minor=6000 AND open_base_carrying_minor=2000
        AND status='partially_settled') THEN
    RAISE EXCEPTION 'Application did not update receivable carrying balance correctly';
  END IF;
  IF (SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=v_advance)<>4000 THEN
    RAISE EXCEPTION 'Base-currency advance carrying balance was not reduced by its application';
  END IF;
  IF (SELECT COUNT(*) FROM sana_cash_transaction WHERE ledger_id=v_ledger)<>1 THEN
    RAISE EXCEPTION 'Advance application must not create another cash transaction';
  END IF;

  -- Reverse part of the application with a compensating journal; never edit the original.
  INSERT INTO sana_journal(ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
      source_type,source_id,description,status,idempotency_key)
  VALUES (v_ledger,v_period,3,'2026-11-29','accounting',
      'customer_advance_application_reversal',v_reversal,'Reverse part of advance application',
      'draft','it-app-reversal-journal')
  RETURNING id INTO v_reversal_journal;
  INSERT INTO sana_journal_line(journal_id,line_no,account_id,party_id,currency,
      debit_minor,credit_minor,base_debit_minor,base_credit_minor,exchange_rate)
  VALUES (v_reversal_journal,1,v_ar_gl,v_party,'IRR',2000,0,2000,0,1),
         (v_reversal_journal,2,v_advance_gl,v_party,'IRR',0,2000,0,2000,1);
  UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_reversal_journal;
  INSERT INTO sana_customer_advance_application_reversal(id,ledger_id,application_id,
      advance_id,obligation_id,party_id,journal_id,currency,amount_minor,base_amount_minor,
      effective_date,reason,idempotency_key)
  VALUES (v_reversal,v_ledger,v_app,v_advance,v_obligation,v_party,v_reversal_journal,
      'IRR',2000,2000,'2026-11-29','Customer correction','it-app-reversal-1');

  IF NOT EXISTS (SELECT 1 FROM sana_obligation
      WHERE id=v_obligation AND settled_minor=4000 AND settled_base_minor=4000
        AND open_base_carrying_minor=4000 AND status='partially_settled') THEN
    RAISE EXCEPTION 'Advance application reversal did not restore receivable balance and carrying value';
  END IF;
  IF (SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=v_advance)<>6000 THEN
    RAISE EXCEPTION 'Base-currency advance carrying balance was not restored by its reversal';
  END IF;
  IF (SELECT COALESCE(SUM(amount_minor),0) FROM sana_customer_advance WHERE ledger_id=v_ledger)
       - (SELECT COALESCE(SUM(amount_minor),0) FROM sana_customer_advance_application WHERE ledger_id=v_ledger)
       + (SELECT COALESCE(SUM(amount_minor),0) FROM sana_customer_advance_application_reversal WHERE ledger_id=v_ledger) <> 6000 THEN
    RAISE EXCEPTION 'Advance balance after reversal did not reconcile to 6000';
  END IF;
  v_blocked := false;
  BEGIN
    UPDATE sana_customer_advance_application_reversal SET amount_minor=1 WHERE id=v_reversal;
  EXCEPTION WHEN OTHERS THEN v_blocked := true;
  END;
  IF NOT v_blocked THEN RAISE EXCEPTION 'Advance application reversal row was mutable'; END IF;

  v_blocked := false;
  BEGIN
    UPDATE sana_customer_advance_application SET amount_minor=1 WHERE id=v_app;
  EXCEPTION WHEN OTHERS THEN v_blocked := true;
  END;
  IF NOT v_blocked THEN RAISE EXCEPTION 'Advance application row was mutable'; END IF;

  -- The reversal restores 2,000 of advance capacity; a new 3,000 application is allowed.
  v_app2 := gen_random_uuid();
  INSERT INTO sana_journal(ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
      source_type,source_id,description,status,idempotency_key)
  VALUES (v_ledger,v_period,4,'2026-11-29','accounting','customer_advance_application',
      v_app2,'Apply restored customer advance','draft','it-app-restored-journal')
  RETURNING id INTO v_app_journal2;
  INSERT INTO sana_journal_line(journal_id,line_no,account_id,party_id,currency,
      debit_minor,credit_minor,base_debit_minor,base_credit_minor,exchange_rate)
  VALUES (v_app_journal2,1,v_advance_gl,v_party,'IRR',3000,0,3000,0,1),
         (v_app_journal2,2,v_ar_gl,v_party,'IRR',0,3000,0,3000,1);
  UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_app_journal2;
  INSERT INTO sana_customer_advance_application(id,ledger_id,advance_id,obligation_id,
      party_id,journal_id,currency,amount_minor,base_amount_minor,effective_date,idempotency_key)
  VALUES (v_app2,v_ledger,v_advance,v_obligation,v_party,v_app_journal2,'IRR',
      3000,3000,'2026-11-29','it-app-restored');

  IF (SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=v_advance)<>3000 THEN
    RAISE EXCEPTION 'Reapplication did not consume the restored advance carrying balance';
  END IF;

  v_app3 := gen_random_uuid();
  INSERT INTO sana_journal(ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
      source_type,source_id,description,status,idempotency_key)
  VALUES (v_ledger,v_period,5,'2026-11-29','accounting','customer_advance_application',
      v_app3,'Attempt over-application','draft','it-app-over-journal')
  RETURNING id INTO v_app_journal2;
  INSERT INTO sana_journal_line(journal_id,line_no,account_id,party_id,currency,
      debit_minor,credit_minor,base_debit_minor,base_credit_minor,exchange_rate)
  VALUES (v_app_journal2,1,v_advance_gl,v_party,'IRR',5000,0,5000,0,1),
         (v_app_journal2,2,v_ar_gl,v_party,'IRR',0,5000,0,5000,1);
  UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_app_journal2;

  v_blocked := false;
  BEGIN
    INSERT INTO sana_customer_advance_application(id,ledger_id,advance_id,obligation_id,
        party_id,journal_id,currency,amount_minor,base_amount_minor,effective_date,idempotency_key)
    VALUES (v_app3,v_ledger,v_advance,v_obligation,v_party,v_app_journal2,'IRR',
        5000,5000,'2026-11-29','it-app-over');
  EXCEPTION WHEN OTHERS THEN v_blocked := true;
  END;
  IF NOT v_blocked THEN RAISE EXCEPTION 'Over-application was accepted'; END IF;

  RAISE NOTICE 'SANA customer advance application integration tests passed';
END;
$$;
