DO $$
DECLARE
 v_business UUID:=gen_random_uuid(); v_ledger UUID; v_period UUID; v_party UUID;
 v_cash_account UUID; v_clearing UUID; v_ar UUID; v_ap UUID;
 v_gain UUID; v_loss UUID; v_ugain UUID; v_uloss UUID; v_financial UUID;
 v_usd_rate UUID; v_eur_rate UUID; v_close_rate UUID;
 v_obligation UUID; v_fx_id UUID:=gen_random_uuid(); v_cash_id UUID:=gen_random_uuid();
 v_cash_journal UUID:=gen_random_uuid(); v_settle_journal UUID:=gen_random_uuid();
 v_reval_run UUID:=gen_random_uuid(); v_reval_journal UUID:=gen_random_uuid();
 v_reversal_id UUID:=gen_random_uuid(); v_refund_cash UUID:=gen_random_uuid();
 v_refund_journal UUID:=gen_random_uuid(); v_reversal_journal UUID:=gen_random_uuid();
 v_settled NUMERIC(20,0); v_open_base NUMERIC(20,0); v_rejected BOOLEAN;
BEGIN
 INSERT INTO sana_business_instance(id,code,display_name,base_currency)
 VALUES(v_business,'FX-IT-'||substr(gen_random_uuid()::text,1,8),'FX Settlement Integration','IRR');
 INSERT INTO sana_business_currency(business_instance_id,currency_code,is_enabled,is_base)
 VALUES(v_business,'IRR',true,true),(v_business,'USD',true,false),(v_business,'EUR',true,false);
 INSERT INTO sana_ledger(business_instance_id,code,name,base_currency,fiscal_year_label)
 VALUES(v_business,'FX-LEDGER','FX Integration Ledger','IRR','2026')
 RETURNING id INTO v_ledger;
 INSERT INTO sana_fiscal_period(ledger_id,code,starts_on,ends_on)
 VALUES(v_ledger,'2026-FX','2026-01-01','2026-12-31') RETURNING id INTO v_period;

 INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance,is_control)
 VALUES(v_ledger,'1000','EUR Bank','asset','D',false) RETURNING id INTO v_cash_account;
 INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
 VALUES(v_ledger,'1190','FX Settlement Clearing','asset','D') RETURNING id INTO v_clearing;
 INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance,is_control)
 VALUES(v_ledger,'1200','Accounts Receivable','asset','D',true) RETURNING id INTO v_ar;
 INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance,is_control)
 VALUES(v_ledger,'2100','Accounts Payable','liability','C',true) RETURNING id INTO v_ap;
 INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
 VALUES(v_ledger,'7100','Realized FX Gain','income','C') RETURNING id INTO v_gain;
 INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
 VALUES(v_ledger,'8100','Realized FX Loss','expense','D') RETURNING id INTO v_loss;
 INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
 VALUES(v_ledger,'7200','Unrealized FX Gain','income','C') RETURNING id INTO v_ugain;
 INSERT INTO sana_account(ledger_id,code,name,account_class,normal_balance)
 VALUES(v_ledger,'8200','Unrealized FX Loss','expense','D') RETURNING id INTO v_uloss;
 INSERT INTO sana_ledger_account_mapping(ledger_id,mapping_code,account_id) VALUES
 (v_ledger,'fx_settlement_clearing',v_clearing),
 (v_ledger,'accounts_receivable',v_ar),(v_ledger,'accounts_payable',v_ap),
 (v_ledger,'fx_realized_gain',v_gain),(v_ledger,'fx_realized_loss',v_loss),
 (v_ledger,'fx_unrealized_gain',v_ugain),(v_ledger,'fx_unrealized_loss',v_uloss);
 INSERT INTO sana_financial_account(ledger_id,code,title,account_kind,gl_account_id,currency)
 VALUES(v_ledger,'EUR-BANK','EUR Bank','bank',v_cash_account,'EUR') RETURNING id INTO v_financial;
 INSERT INTO sana_party(business_instance_id,party_kind,display_name)
 VALUES(v_business,'organization','FX Customer') RETURNING id INTO v_party;

 INSERT INTO sana_exchange_rate(business_instance_id,base_currency,quote_currency,rate,
     effective_at,source_kind,status,approved_at)
 VALUES(v_business,'USD','IRR',42000,'2026-11-01T00:00:00Z','manual','approved',now())
 RETURNING id INTO v_usd_rate;
 INSERT INTO sana_exchange_rate(business_instance_id,base_currency,quote_currency,rate,
     effective_at,source_kind,status,approved_at)
 VALUES(v_business,'EUR','IRR',46000,'2026-11-01T00:00:00Z','manual','approved',now())
 RETURNING id INTO v_eur_rate;
 INSERT INTO sana_obligation(ledger_id,party_id,direction,document_type,description,issue_date,
     currency,amount_minor,source_module,base_currency,amount_base_minor,open_base_carrying_minor,
     currency_minor_unit_digits,base_currency_minor_unit_digits,exchange_rate_id,exchange_rate,fx_rounding_mode)
 VALUES(v_ledger,v_party,'receivable','invoice','USD invoice','2026-11-01',
     'USD',10000,'sales','IRR',4200000,4200000,2,0,v_usd_rate,42000,'ROUND_HALF_UP')
 RETURNING id INTO v_obligation;

 -- Cash movement: EUR 45.00 received, worth IRR 2,070,000 at the approved rate.
 INSERT INTO sana_journal(id,ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
     source_type,source_id,description,status,idempotency_key)
 VALUES(v_cash_journal,v_ledger,v_period,1,'2026-11-28','treasury','cash_transaction',
     v_cash_id,'EUR receipt','draft','fx-it-cash-journal');
 INSERT INTO sana_journal_line(journal_id,line_no,account_id,currency,debit_minor,credit_minor,
     base_debit_minor,base_credit_minor,exchange_rate)
 VALUES(v_cash_journal,1,v_cash_account,'EUR',4500,0,2070000,0,46000),
       (v_cash_journal,2,v_clearing,'EUR',0,4500,0,2070000,46000);
 UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_cash_journal;
 INSERT INTO sana_cash_transaction(id,ledger_id,financial_account_id,direction,amount_minor,
     currency,effective_date,counterparty_party_id,source_module,source_type,source_id,status,
     journal_id,idempotency_key)
 VALUES(v_cash_id,v_ledger,v_financial,'I',4500,'EUR','2026-11-28',v_party,'accounting',
     'fx_settlement',v_fx_id,'confirmed',v_cash_journal,'fx-it-cash');

 -- Settlement journal: clear 50 USD of receivable; 30,000 IRR is a realized loss.
 INSERT INTO sana_journal(id,ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
     source_type,source_id,description,status,idempotency_key)
 VALUES(v_settle_journal,v_ledger,v_period,2,'2026-11-28','accounting','fx_settlement',
     v_fx_id,'FX settlement journal','draft','fx-it-settle-journal');
 INSERT INTO sana_journal_line(journal_id,line_no,account_id,currency,debit_minor,credit_minor,
     base_debit_minor,base_credit_minor,exchange_rate,party_id)
 VALUES(v_settle_journal,1,v_clearing,'EUR',4500,0,2070000,0,46000,NULL),
       (v_settle_journal,2,v_ar,'USD',0,5000,0,2100000,42000,v_party),
       (v_settle_journal,3,v_loss,'IRR',30000,0,30000,0,1,NULL);
 UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_settle_journal;

 INSERT INTO sana_fx_settlement(id,ledger_id,obligation_id,cash_transaction_id,cash_journal_id,
     settlement_journal_id,direction,obligation_currency,settlement_currency,base_currency,
     obligation_amount_minor,settlement_amount_minor,carrying_base_minor,settlement_base_minor,
     realized_gain_minor,realized_loss_minor,obligation_exchange_rate_id,obligation_exchange_rate,
     settlement_exchange_rate_id,settlement_exchange_rate,rounding_mode,effective_date,idempotency_key)
 VALUES(v_fx_id,v_ledger,v_obligation,v_cash_id,v_cash_journal,v_settle_journal,'receivable',
     'USD','EUR','IRR',5000,4500,2100000,2070000,0,30000,v_usd_rate,42000,
     v_eur_rate,46000,'ROUND_HALF_UP','2026-11-28','fx-it-settlement');

 SELECT settled_minor,open_base_carrying_minor INTO v_settled,v_open_base
 FROM sana_obligation WHERE id=v_obligation;
 IF v_settled<>5000 OR v_open_base<>2100000 THEN
  RAISE EXCEPTION 'FX settlement did not update the partial obligation and base carrying balance';
 END IF;

 -- Closing valuation at 43,000 IRR/USD: remaining 50 USD rises by 50,000 IRR.
 INSERT INTO sana_exchange_rate(business_instance_id,base_currency,quote_currency,rate,
     effective_at,source_kind,status,approved_at)
 VALUES(v_business,'USD','IRR',43000,'2026-11-28T00:00:00Z','manual','approved',now())
 RETURNING id INTO v_close_rate;
 INSERT INTO sana_journal(id,ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
     source_type,source_id,description,status,idempotency_key)
 VALUES(v_reval_journal,v_ledger,v_period,3,'2026-11-28','accounting','fx_revaluation',
     v_reval_run,'Period-end FX revaluation','draft','fx-it-reval-journal');
 INSERT INTO sana_journal_line(journal_id,line_no,account_id,currency,debit_minor,credit_minor,
     base_debit_minor,base_credit_minor,exchange_rate,party_id)
 VALUES(v_reval_journal,1,v_ar,'IRR',50000,0,50000,0,1,v_party),
       (v_reval_journal,2,v_ugain,'IRR',0,50000,0,50000,1,NULL);
 UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_reval_journal;
 INSERT INTO sana_fx_revaluation_run(id,ledger_id,fiscal_period_id,as_of_date,base_currency,
     rounding_mode,journal_id,idempotency_key)
 VALUES(v_reval_run,v_ledger,v_period,'2026-11-28','IRR','ROUND_HALF_UP',
     v_reval_journal,'fx-it-revaluation');
 INSERT INTO sana_fx_revaluation_item(run_id,ledger_id,obligation_id,currency,rate_id,closing_rate,
     outstanding_minor,carrying_base_minor,closing_base_minor,unrealized_gain_minor,unrealized_loss_minor)
 VALUES(v_reval_run,v_ledger,v_obligation,'USD',v_close_rate,43000,
     5000,2100000,2150000,50000,0);
 SELECT open_base_carrying_minor INTO v_open_base FROM sana_obligation WHERE id=v_obligation;
 IF v_open_base<>2150000 THEN
  RAISE EXCEPTION 'Period-end revaluation did not advance the open carrying value';
 END IF;

 -- Reverse the FX settlement and refund the customer at the original payment rate.
 INSERT INTO sana_journal(id,ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
     source_type,source_id,description,status,idempotency_key)
 VALUES(v_refund_journal,v_ledger,v_period,4,'2026-11-28','treasury','cash_transaction',
     v_refund_cash,'EUR customer refund','draft','fx-it-refund-cash-journal');
 INSERT INTO sana_journal_line(journal_id,line_no,account_id,currency,debit_minor,credit_minor,
     base_debit_minor,base_credit_minor,exchange_rate)
 VALUES(v_refund_journal,1,v_clearing,'EUR',4500,0,2070000,0,46000),
       (v_refund_journal,2,v_cash_account,'EUR',0,4500,0,2070000,46000);
 UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_refund_journal;
 INSERT INTO sana_cash_transaction(id,ledger_id,financial_account_id,direction,amount_minor,
     currency,effective_date,counterparty_party_id,source_module,source_type,source_id,status,
     journal_id,idempotency_key)
 VALUES(v_refund_cash,v_ledger,v_financial,'O',4500,'EUR','2026-11-28',v_party,'accounting',
     'fx_settlement_refund',v_reversal_id,'confirmed',v_refund_journal,'fx-it-refund');

 INSERT INTO sana_journal(id,ledger_id,fiscal_period_id,journal_no,journal_date,source_module,
     source_type,source_id,description,status,idempotency_key)
 VALUES(v_reversal_journal,v_ledger,v_period,5,'2026-11-28','accounting','fx_settlement_reversal',
     v_reversal_id,'Reverse FX settlement','draft','fx-it-reversal-journal');
 INSERT INTO sana_journal_line(journal_id,line_no,account_id,currency,debit_minor,credit_minor,
     base_debit_minor,base_credit_minor,exchange_rate,party_id)
 VALUES(v_reversal_journal,1,v_ar,'USD',5000,0,2100000,0,42000,v_party),
       (v_reversal_journal,2,v_clearing,'EUR',0,4500,0,2070000,46000,NULL),
       (v_reversal_journal,3,v_loss,'IRR',0,30000,0,30000,1,NULL);
 UPDATE sana_journal SET status='posted',posted_at=now() WHERE id=v_reversal_journal;

 INSERT INTO sana_fx_settlement_reversal(id,ledger_id,original_fx_settlement_id,obligation_id,
     refund_cash_transaction_id,refund_cash_journal_id,reversal_journal_id,
     obligation_amount_minor,original_settlement_amount_minor,original_settlement_base_minor,
     carrying_base_minor,reversed_realized_gain_minor,reversed_realized_loss_minor,
     refund_currency,refund_amount_minor,refund_base_minor,refund_exchange_rate_id,
     refund_exchange_rate,rounding_mode,reason,effective_date,idempotency_key)
 VALUES(v_reversal_id,v_ledger,v_fx_id,v_obligation,v_refund_cash,v_refund_journal,
     v_reversal_journal,5000,4500,2070000,2100000,0,30000,'EUR',4500,2070000,
     v_eur_rate,46000,'ROUND_HALF_UP','Refund and reverse original receipt',
     '2026-11-28','fx-it-reversal');

 SELECT settled_minor,open_base_carrying_minor INTO v_settled,v_open_base
 FROM sana_obligation WHERE id=v_obligation;
 IF v_settled<>0 OR v_open_base<>4250000 THEN
  RAISE EXCEPTION 'FX reversal did not restore the original obligation and carrying value';
 END IF;

 v_rejected:=false;
 BEGIN UPDATE sana_fx_settlement SET realized_loss_minor=0 WHERE id=v_fx_id;
 EXCEPTION WHEN OTHERS THEN v_rejected:=true; END;
 IF NOT v_rejected THEN RAISE EXCEPTION 'FX settlement snapshot was mutable'; END IF;
 v_rejected:=false;
 BEGIN UPDATE sana_fx_revaluation_item SET closing_rate=1 WHERE run_id=v_reval_run;
 EXCEPTION WHEN OTHERS THEN v_rejected:=true; END;
 IF NOT v_rejected THEN RAISE EXCEPTION 'FX revaluation snapshot was mutable'; END IF;
 v_rejected:=false;
 BEGIN UPDATE sana_fx_settlement_reversal SET reason='tampered' WHERE id=v_reversal_id;
 EXCEPTION WHEN OTHERS THEN v_rejected:=true; END;
 IF NOT v_rejected THEN RAISE EXCEPTION 'FX settlement reversal snapshot was mutable'; END IF;

 RAISE NOTICE 'SANA FX settlement and revaluation integration tests passed';
END;
$$;
