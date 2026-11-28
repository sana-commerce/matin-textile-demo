-- Behavioral integration tests for cash settlement and append-only reversals.
DO $$
DECLARE
    v_business UUID := gen_random_uuid();
    v_ledger UUID;
    v_period UUID;
    v_cash_account UUID;
    v_receivable_account UUID;
    v_financial UUID;
    v_party UUID;
    v_obligation UUID;
    v_cash UUID;
    v_allocation UUID;
    v_reversal UUID;
    v_refund_cash UUID;
    v_refund_journal UUID;
    v_refund_link UUID;
    v_balance NUMERIC(20,0);
    v_status VARCHAR(20);
    v_rejected BOOLEAN;
BEGIN
    INSERT INTO sana_business_instance(id,code,display_name,base_currency)
    VALUES (v_business,'IT-BUSINESS','Integration Test Business','IRR');

    INSERT INTO sana_ledger(business_instance_id,code,name,base_currency,fiscal_year_label)
    VALUES (v_business,'IT-LEDGER','Integration Test Ledger','IRR','1405')
    RETURNING id INTO v_ledger;

    INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
    VALUES (v_ledger,'1000','Cash','asset','D') RETURNING id INTO v_cash_account;
    INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
    VALUES (v_ledger,'1100','Receivables','asset','D') RETURNING id INTO v_receivable_account;

    INSERT INTO sana_fiscal_period(ledger_id,code,starts_on,ends_on)
    VALUES (v_ledger,'1405-01','2026-03-21','2027-03-20') RETURNING id INTO v_period;

    INSERT INTO sana_financial_account(ledger_id,code,title,account_kind,gl_account_id,currency)
    VALUES (v_ledger,'CASH','Test Cash','cash',v_cash_account,'IRR')
    RETURNING id INTO v_financial;

    INSERT INTO sana_party(business_instance_id,party_kind,display_name)
    VALUES (v_business,'organization','Integration Customer') RETURNING id INTO v_party;

    INSERT INTO sana_obligation(ledger_id,party_id,direction,document_type,description,
                                issue_date,currency,amount_minor,source_module)
    VALUES (v_ledger,v_party,'receivable','test_invoice','Integration receivable',
            '2026-11-28','IRR',1000,'test')
    RETURNING id INTO v_obligation;

    INSERT INTO sana_cash_transaction(ledger_id,financial_account_id,direction,amount_minor,
        currency,effective_date,counterparty_party_id,source_module,status,idempotency_key)
    VALUES (v_ledger,v_financial,'I',1000,'IRR','2026-11-28',v_party,'test','confirmed','it-cash-1')
    RETURNING id INTO v_cash;

    INSERT INTO sana_settlement_allocation(ledger_id,cash_transaction_id,obligation_type,
        obligation_id,allocated_minor,currency,idempotency_key)
    VALUES (v_ledger,v_cash,'receivable',v_obligation,1000,'IRR','it-allocation-1')
    RETURNING id INTO v_allocation;

    SELECT settled_minor,status INTO v_balance,v_status
      FROM sana_obligation WHERE id=v_obligation;
    IF v_balance <> 1000 OR v_status <> 'settled' THEN
        RAISE EXCEPTION 'Initial settlement did not update obligation balance correctly';
    END IF;

    INSERT INTO sana_settlement_reversal(ledger_id,original_allocation_id,obligation_id,
        amount_minor,reason,idempotency_key)
    VALUES (v_ledger,v_allocation,v_obligation,400,'Partial correction','it-reversal-1')
    RETURNING id INTO v_reversal;

    SELECT settled_minor,status INTO v_balance,v_status
      FROM sana_obligation WHERE id=v_obligation;
    IF v_balance <> 600 OR v_status <> 'partially_settled' THEN
        RAISE EXCEPTION 'Partial reversal did not restore outstanding balance';
    END IF;

    v_refund_cash := gen_random_uuid();
    INSERT INTO sana_journal(ledger_id,fiscal_period_id,journal_no,journal_date,
        source_module,source_type,source_id,description,status,idempotency_key)
    VALUES (v_ledger,v_period,1,'2026-11-28','treasury','cash_transaction',
        v_refund_cash,'Refund test journal','draft','it-refund-journal')
    RETURNING id INTO v_refund_journal;
    INSERT INTO sana_journal_line(journal_id,line_no,account_id,currency,debit_minor,
        credit_minor,base_debit_minor,base_credit_minor)
    VALUES (v_refund_journal,1,v_receivable_account,'IRR',400,0,400,0),
           (v_refund_journal,2,v_cash_account,'IRR',0,400,0,400);
    UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_refund_journal;

    INSERT INTO sana_cash_transaction(id,ledger_id,financial_account_id,direction,amount_minor,
        currency,effective_date,counterparty_party_id,source_module,source_type,source_id,
        status,journal_id,idempotency_key)
    VALUES (v_refund_cash,v_ledger,v_financial,'O',400,'IRR','2026-11-28',v_party,
        'accounting','settlement_refund',v_reversal,'confirmed',v_refund_journal,'it-refund-1');

    INSERT INTO sana_settlement_reversal_cash_link(ledger_id,reversal_id,cash_transaction_id)
    VALUES (v_ledger,v_reversal,v_refund_cash) RETURNING id INTO v_refund_link;

    IF NOT EXISTS (SELECT 1 FROM sana_settlement_reversal_cash_link
                   WHERE id=v_refund_link AND cash_transaction_id=v_refund_cash) THEN
        RAISE EXCEPTION 'Actual cash refund was not linked to the settlement reversal';
    END IF;

    v_rejected := false;
    BEGIN
        UPDATE sana_settlement_reversal_cash_link SET ledger_id=gen_random_uuid()
         WHERE id=v_refund_link;
    EXCEPTION WHEN OTHERS THEN
        v_rejected := true;
    END;
    IF NOT v_rejected THEN
        RAISE EXCEPTION 'Refund link update was not rejected';
    END IF;

    v_rejected := false;
    BEGIN
        INSERT INTO sana_settlement_reversal(ledger_id,original_allocation_id,obligation_id,
            amount_minor,reason,idempotency_key)
        VALUES (v_ledger,v_allocation,v_obligation,601,'Over reversal','it-reversal-over');
    EXCEPTION WHEN OTHERS THEN
        v_rejected := true;
    END;
    IF NOT v_rejected THEN
        RAISE EXCEPTION 'Cumulative over-reversal was not rejected';
    END IF;

    v_rejected := false;
    BEGIN
        UPDATE sana_settlement_reversal SET reason='tampered' WHERE id=v_reversal;
    EXCEPTION WHEN OTHERS THEN
        v_rejected := true;
    END;
    IF NOT v_rejected THEN
        RAISE EXCEPTION 'Reversal update was not rejected';
    END IF;

    v_rejected := false;
    BEGIN
        DELETE FROM sana_settlement_reversal WHERE id=v_reversal;
    EXCEPTION WHEN OTHERS THEN
        v_rejected := true;
    END;
    IF NOT v_rejected THEN
        RAISE EXCEPTION 'Reversal delete was not rejected';
    END IF;

    RAISE NOTICE 'SANA accounting integration tests passed';
END;
$$;
