-- End-to-end database test for outgoing bank payments settling supplier payables.
DO $$
DECLARE
    v_business UUID := gen_random_uuid();
    v_ledger UUID;
    v_period UUID;
    v_bank_gl UUID;
    v_payable_gl UUID;
    v_bank UUID;
    v_supplier UUID;
    v_obligation UUID;
    v_cash UUID := gen_random_uuid();
    v_journal UUID := gen_random_uuid();
    v_settled NUMERIC(20,0);
    v_status VARCHAR(20);
BEGIN
    INSERT INTO sana_business_instance(id,code,display_name,base_currency)
    VALUES (v_business,'IT-SUPPLIER-PAY','Supplier Payment Integration Business','IRR');

    INSERT INTO sana_ledger(business_instance_id,code,name,base_currency,fiscal_year_label)
    VALUES (v_business,'IT-SUPPLIER-PAY-LEDGER','Supplier Payment Ledger','IRR','1405')
    RETURNING id INTO v_ledger;

    INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
    VALUES (v_ledger,'1000','Bank','asset','D') RETURNING id INTO v_bank_gl;
    INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
    VALUES (v_ledger,'2100','Accounts Payable','liability','C') RETURNING id INTO v_payable_gl;

    INSERT INTO sana_fiscal_period(ledger_id,code,starts_on,ends_on)
    VALUES (v_ledger,'1405-01','2026-03-21','2027-03-20') RETURNING id INTO v_period;

    INSERT INTO sana_financial_account(ledger_id,code,title,account_kind,gl_account_id,currency)
    VALUES (v_ledger,'BANK-1','Supplier Payment Bank','bank',v_bank_gl,'IRR')
    RETURNING id INTO v_bank;

    INSERT INTO sana_party(business_instance_id,party_kind,display_name)
    VALUES (v_business,'organization','Textile Supplier') RETURNING id INTO v_supplier;

    INSERT INTO sana_obligation(ledger_id,party_id,direction,document_type,description,
                                issue_date,currency,amount_minor,source_module)
    VALUES (v_ledger,v_supplier,'payable','purchase_invoice','Supplier payable',
            '2026-11-29','IRR',2500,'test')
    RETURNING id INTO v_obligation;

    INSERT INTO sana_journal(id,ledger_id,fiscal_period_id,journal_no,journal_date,
        source_module,source_type,source_id,description,status,idempotency_key)
    VALUES (v_journal,v_ledger,v_period,1,'2026-11-29','treasury','cash_transaction',
        v_cash,'Supplier bank payment','draft','it-supplier-pay-journal');
    INSERT INTO sana_journal_line(journal_id,line_no,account_id,currency,debit_minor,
        credit_minor,base_debit_minor,base_credit_minor)
    VALUES (v_journal,1,v_payable_gl,'IRR',2500,0,2500,0),
           (v_journal,2,v_bank_gl,'IRR',0,2500,0,2500);
    UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_journal;

    INSERT INTO sana_cash_transaction(id,ledger_id,financial_account_id,direction,
        amount_minor,currency,effective_date,counterparty_party_id,source_module,
        source_type,source_id,status,journal_id,idempotency_key)
    VALUES (v_cash,v_ledger,v_bank,'O',2500,'IRR','2026-11-29',v_supplier,'treasury',
        'supplier_payment',v_obligation,'confirmed',v_journal,'it-supplier-pay-cash');

    INSERT INTO sana_settlement_allocation(ledger_id,cash_transaction_id,obligation_type,
        obligation_id,allocated_minor,currency,idempotency_key)
    VALUES (v_ledger,v_cash,'payable',v_obligation,2500,'IRR','it-supplier-pay-allocation');

    SELECT settled_minor,status INTO v_settled,v_status
      FROM sana_obligation WHERE id=v_obligation;
    IF v_settled <> 2500 OR v_status <> 'settled' THEN
        RAISE EXCEPTION 'Supplier payable was not settled by the outgoing bank payment';
    END IF;

    RAISE NOTICE 'SANA supplier payment integration tests passed';
END;
$$;
