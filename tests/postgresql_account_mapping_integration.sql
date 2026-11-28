-- Ledger account mapping constraints: business/ledger scope and account nature.
BEGIN;
DO $$
DECLARE
  v_business UUID := gen_random_uuid();
  v_ledger UUID;
  v_other_ledger UUID;
  v_ar UUID;
  v_ap UUID;
  v_revenue UUID;
  v_expense UUID;
  v_advance UUID;
  v_advance_noncontrol UUID;
  v_blocked BOOLEAN;
BEGIN
  INSERT INTO sana_business_instance
    (id,code,display_name,base_currency,timezone,default_language)
  VALUES (v_business,'ci-map-'||replace(gen_random_uuid()::text,'-',''),
          'CI Account Mapping','IRR','Asia/Tehran','fa');

  INSERT INTO sana_ledger
    (business_instance_id,code,name,base_currency,fiscal_year_label)
  VALUES (v_business,'MAP-1','Mapping Ledger','IRR','1405')
  RETURNING id INTO v_ledger;
  INSERT INTO sana_ledger
    (business_instance_id,code,name,base_currency,fiscal_year_label)
  VALUES (v_business,'MAP-2','Other Mapping Ledger','IRR','1405')
  RETURNING id INTO v_other_ledger;

  INSERT INTO sana_account (ledger_id,code,name,account_class,normal_balance,is_control)
  VALUES (v_ledger,'1100','Accounts Receivable','asset','D',true)
  RETURNING id INTO v_ar;
  INSERT INTO sana_account (ledger_id,code,name,account_class,normal_balance,is_control)
  VALUES (v_ledger,'2100','Accounts Payable','liability','C',true)
  RETURNING id INTO v_ap;
  INSERT INTO sana_account (ledger_id,code,name,account_class,normal_balance)
  VALUES (v_ledger,'4100','Sales Revenue','income','C')
  RETURNING id INTO v_revenue;
  INSERT INTO sana_account (ledger_id,code,name,account_class,normal_balance)
  VALUES (v_ledger,'5100','Operating Expense','expense','D')
  RETURNING id INTO v_expense;
  INSERT INTO sana_account (ledger_id,code,name,account_class,normal_balance,is_control)
  VALUES (v_ledger,'2200','Customer Advances','liability','C',true)
  RETURNING id INTO v_advance;
  INSERT INTO sana_account (ledger_id,code,name,account_class,normal_balance,is_control)
  VALUES (v_ledger,'2210','Uncontrolled Customer Advances','liability','C',false)
  RETURNING id INTO v_advance_noncontrol;

  INSERT INTO sana_ledger_account_mapping (ledger_id,mapping_code,account_id)
  VALUES (v_ledger,'accounts_receivable',v_ar),
         (v_ledger,'accounts_payable',v_ap),
         (v_ledger,'sales_revenue',v_revenue),
         (v_ledger,'purchase_expense',v_expense),
         (v_ledger,'customer_advances',v_advance);

  v_blocked := false;
  BEGIN
    INSERT INTO sana_ledger_account_mapping (ledger_id,mapping_code,account_id)
    VALUES (v_ledger,'customer_advances',v_ar);
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Asset account was accepted for customer advances liability mapping';
  END IF;

  v_blocked := false;
  BEGIN
    UPDATE sana_ledger_account_mapping SET account_id=v_advance_noncontrol
     WHERE ledger_id=v_ledger AND mapping_code='customer_advances';
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Non-control liability account was accepted for customer advances mapping';
  END IF;

  v_blocked := false;
  BEGIN
    INSERT INTO sana_ledger_account_mapping (ledger_id,mapping_code,account_id)
    VALUES (v_ledger,'accounts_payable',v_revenue);
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Wrong account class was accepted for payable mapping';
  END IF;

  v_blocked := false;
  BEGIN
    INSERT INTO sana_ledger_account_mapping (ledger_id,mapping_code,account_id)
    VALUES (v_other_ledger,'sales_revenue',v_revenue);
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Cross-ledger account mapping was accepted';
  END IF;

  v_blocked := false;
  BEGIN
    UPDATE sana_account SET is_active=false WHERE id=v_ar;
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Mapped control account could be deactivated without remapping';
  END IF;

  v_blocked := false;
  BEGIN
    UPDATE sana_ledger_account_mapping
       SET account_id=v_expense
     WHERE ledger_id=v_ledger AND mapping_code='sales_revenue';
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Invalid mapping replacement was accepted';
  END IF;
END;
$$;
ROLLBACK;
