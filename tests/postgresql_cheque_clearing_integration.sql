-- Database-level controls for cheque deposit account and accounted clearing.
DO $$
DECLARE
    v_business UUID := gen_random_uuid();
    v_ledger UUID;
    v_period UUID;
    v_bank_gl UUID;
    v_receivable_gl UUID;
    v_bank UUID;
    v_party UUID;
    v_obligation UUID;
    v_cheque UUID := gen_random_uuid();
    v_cash UUID := gen_random_uuid();
    v_journal UUID := gen_random_uuid();
    v_second_cheque UUID := gen_random_uuid();
    v_residual_cheque UUID := gen_random_uuid();
    v_residual_obligation UUID;
    v_residual_cash UUID := gen_random_uuid();
    v_residual_journal UUID := gen_random_uuid();
    v_advances_gl UUID;
    v_advance_id UUID;
    v_rejected BOOLEAN := false;
    v_status VARCHAR(24);
BEGIN
    INSERT INTO sana_business_instance(id,code,display_name,base_currency)
    VALUES (v_business,'IT-CHEQUE','Cheque Clearing Integration Business','IRR');

    INSERT INTO sana_ledger(business_instance_id,code,name,base_currency,fiscal_year_label)
    VALUES (v_business,'IT-CHEQUE-LEDGER','Cheque Clearing Ledger','IRR','1405')
    RETURNING id INTO v_ledger;

    INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
    VALUES (v_ledger,'1000','Bank','asset','D') RETURNING id INTO v_bank_gl;
    INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance,is_control)
    VALUES (v_ledger,'1100','Receivables','asset','D',true) RETURNING id INTO v_receivable_gl;
    INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
    VALUES (v_ledger,'2100','Customer Advances','liability','C') RETURNING id INTO v_advances_gl;
    INSERT INTO sana_ledger_account_mapping(ledger_id,mapping_code,account_id)
    VALUES (v_ledger,'accounts_receivable',v_receivable_gl),
           (v_ledger,'customer_advances',v_advances_gl);

    INSERT INTO sana_fiscal_period(ledger_id,code,starts_on,ends_on)
    VALUES (v_ledger,'1405-01','2026-03-21','2027-03-20') RETURNING id INTO v_period;

    INSERT INTO sana_financial_account(ledger_id,code,title,account_kind,gl_account_id,currency)
    VALUES (v_ledger,'BANK-1','Test Bank Account','bank',v_bank_gl,'IRR')
    RETURNING id INTO v_bank;

    INSERT INTO sana_party(business_instance_id,party_kind,display_name)
    VALUES (v_business,'organization','Cheque Customer') RETURNING id INTO v_party;

    INSERT INTO sana_obligation(ledger_id,party_id,direction,document_type,description,
                                issue_date,currency,amount_minor,source_module)
    VALUES (v_ledger,v_party,'receivable','test_invoice','Cheque clearing receivable',
            '2026-11-29','IRR',1000,'test')
    RETURNING id INTO v_obligation;

    INSERT INTO sana_cheque(id,ledger_id,cheque_number,received_from_party_id,
        amount_minor,currency,due_date,current_holder_type,status,receipt_idempotency_key)
    VALUES (v_cheque,v_ledger,'CHQ-IT-1',v_party,1000,'IRR','2026-12-15','business','in_custody','it-cheque-receipt-1');

    PERFORM set_config('sana.treasury_transition','on',true);
    UPDATE sana_cheque
       SET status='deposited',current_holder_type='bank',
           deposit_financial_account_id=v_bank
     WHERE id=v_cheque;

    INSERT INTO sana_journal(id,ledger_id,fiscal_period_id,journal_no,journal_date,
        source_module,source_type,source_id,description,status,idempotency_key)
    VALUES (v_journal,v_ledger,v_period,1,'2026-11-29','treasury','cash_transaction',
        v_cash,'Cleared customer cheque','draft','it-cheque-journal');
    INSERT INTO sana_journal_line(journal_id,line_no,account_id,currency,debit_minor,
        credit_minor,base_debit_minor,base_credit_minor)
    VALUES (v_journal,1,v_bank_gl,'IRR',1000,0,1000,0),
           (v_journal,2,v_receivable_gl,'IRR',0,1000,0,1000);
    UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_journal;

    INSERT INTO sana_cash_transaction(id,ledger_id,financial_account_id,direction,
        amount_minor,currency,effective_date,counterparty_party_id,source_module,
        source_type,source_id,status,journal_id,idempotency_key)
    VALUES (v_cash,v_ledger,v_bank,'I',1000,'IRR','2026-11-29',v_party,'treasury',
        'cheque_clearing',v_cheque,'confirmed',v_journal,'it-cheque-cash');

    INSERT INTO sana_settlement_allocation(ledger_id,cash_transaction_id,obligation_type,
        obligation_id,allocated_minor,currency,idempotency_key)
    VALUES (v_ledger,v_cash,'receivable',v_obligation,1000,'IRR','it-cheque-allocation');

    UPDATE sana_cheque SET status='cleared' WHERE id=v_cheque;
    SELECT status INTO v_status FROM sana_cheque WHERE id=v_cheque;
    IF v_status <> 'cleared' THEN
        RAISE EXCEPTION 'Cheque did not reach cleared state after matching bank receipt and receivable allocation';
    END IF;

    v_rejected := false;
    BEGIN
        UPDATE sana_cheque SET deposit_financial_account_id=gen_random_uuid()
         WHERE id=v_cheque;
    EXCEPTION WHEN OTHERS THEN
        v_rejected := true;
    END;
    IF NOT v_rejected THEN
        RAISE EXCEPTION 'Recorded cheque deposit bank account was mutable';
    END IF;

    INSERT INTO sana_cheque(id,ledger_id,cheque_number,received_from_party_id,
        amount_minor,currency,due_date,current_holder_type,status,receipt_idempotency_key)
    VALUES (v_second_cheque,v_ledger,'CHQ-IT-2',v_party,500,'IRR','2026-12-20','business','in_custody','it-cheque-receipt-2');
    UPDATE sana_cheque
       SET status='deposited',current_holder_type='bank',
           deposit_financial_account_id=v_bank
     WHERE id=v_second_cheque;

    v_rejected := false;
    BEGIN
        UPDATE sana_cheque SET status='cleared' WHERE id=v_second_cheque;
    EXCEPTION WHEN OTHERS THEN
        v_rejected := true;
    END;
    IF NOT v_rejected THEN
        RAISE EXCEPTION 'Cheque clearing without a posted bank receipt and receivable allocation was not rejected';
    END IF;

    -- A single cleared cheque may settle one invoice and carry the residual as advance.
    INSERT INTO sana_obligation(ledger_id,party_id,direction,document_type,description,
                                issue_date,currency,amount_minor,source_module)
    VALUES (v_ledger,v_party,'receivable','test_invoice','Partial cheque clearing receivable',
            '2026-11-29','IRR',700,'test')
    RETURNING id INTO v_residual_obligation;
    INSERT INTO sana_cheque(id,ledger_id,cheque_number,received_from_party_id,
        amount_minor,currency,due_date,current_holder_type,status,receipt_idempotency_key)
    VALUES (v_residual_cheque,v_ledger,'CHQ-IT-RESIDUAL',v_party,1000,'IRR',
            '2026-12-22','business','in_custody','it-cheque-residual-receipt');
    UPDATE sana_cheque SET status='deposited',current_holder_type='bank',
        deposit_financial_account_id=v_bank WHERE id=v_residual_cheque;

    INSERT INTO sana_journal(id,ledger_id,fiscal_period_id,journal_no,journal_date,
        source_module,source_type,source_id,description,status,idempotency_key)
    VALUES (v_residual_journal,v_ledger,v_period,2,'2026-11-29','treasury',
        'cash_transaction',v_residual_cash,'Cheque with customer advance residual',
        'draft','it-cheque-residual-journal');
    INSERT INTO sana_journal_line(journal_id,line_no,account_id,currency,debit_minor,
        credit_minor,base_debit_minor,base_credit_minor,party_id)
    VALUES (v_residual_journal,1,v_bank_gl,'IRR',1000,0,1000,0,NULL),
           (v_residual_journal,2,v_receivable_gl,'IRR',0,700,0,700,v_party),
           (v_residual_journal,3,v_advances_gl,'IRR',0,300,0,300,v_party);
    UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_residual_journal;

    INSERT INTO sana_cash_transaction(id,ledger_id,financial_account_id,direction,
        amount_minor,currency,effective_date,counterparty_party_id,source_module,
        source_type,source_id,status,journal_id,idempotency_key)
    VALUES (v_residual_cash,v_ledger,v_bank,'I',1000,'IRR','2026-11-29',v_party,
        'treasury','cheque_clearing',v_residual_cheque,'confirmed',v_residual_journal,
        'it-cheque-residual-cash');
    INSERT INTO sana_settlement_allocation(ledger_id,cash_transaction_id,obligation_type,
        obligation_id,allocated_minor,currency,idempotency_key)
    VALUES (v_ledger,v_residual_cash,'receivable',v_residual_obligation,700,'IRR',
        'it-cheque-residual-allocation');
    INSERT INTO sana_customer_advance(ledger_id,party_id,cash_transaction_id,
        receipt_journal_id,currency,amount_minor,base_currency,amount_base_minor,
        effective_date,idempotency_key)
    VALUES (v_ledger,v_party,v_residual_cash,v_residual_journal,'IRR',300,'IRR',300,
        '2026-11-29','it-cheque-residual-advance');
    UPDATE sana_cheque SET status='cleared' WHERE id=v_residual_cheque;
    SELECT id INTO v_advance_id FROM sana_customer_advance
     WHERE cash_transaction_id=v_residual_cash;
    IF v_advance_id IS NULL THEN
        RAISE EXCEPTION 'Cheque residual was not recorded as customer advance';
    END IF;

    RAISE NOTICE 'SANA cheque clearing database integration tests passed';
END;
$$;
