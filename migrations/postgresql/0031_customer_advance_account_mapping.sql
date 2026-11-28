-- SANA customer advances: explicit ledger-scoped liability account mapping.
-- Customer advances are unearned/unapplied customer funds, never revenue or AR.
BEGIN;
ALTER TABLE sana_ledger_account_mapping
  DROP CONSTRAINT IF EXISTS sana_ledger_account_mapping_mapping_code_check;
ALTER TABLE sana_ledger_account_mapping
  ADD CONSTRAINT sana_ledger_account_mapping_mapping_code_check
  CHECK (mapping_code IN (
    'accounts_receivable','accounts_payable','sales_revenue','purchase_expense',
    'inventory_asset','cost_of_goods_sold','sales_discount','purchase_discount',
    'output_tax_payable','input_tax_receivable',
    'fx_settlement_clearing','fx_realized_gain','fx_realized_loss',
    'fx_unrealized_gain','fx_unrealized_loss','customer_advances'
  ));
CREATE OR REPLACE FUNCTION sana_validate_ledger_account_mapping()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_class VARCHAR(20);
  v_control BOOLEAN;
  v_active BOOLEAN;
  v_expected VARCHAR(20);
  v_requires_control BOOLEAN := false;
BEGIN
  SELECT account_class,is_control,is_active INTO v_class,v_control,v_active
    FROM sana_account WHERE ledger_id=NEW.ledger_id AND id=NEW.account_id FOR KEY SHARE;
  IF NOT FOUND OR NOT v_active THEN
    RAISE EXCEPTION 'Mapped account must be active and belong to the selected ledger';
  END IF;
  v_expected := CASE NEW.mapping_code
    WHEN 'accounts_receivable' THEN 'asset'
    WHEN 'accounts_payable' THEN 'liability'
    WHEN 'sales_revenue' THEN 'income'
    WHEN 'purchase_expense' THEN 'expense'
    WHEN 'inventory_asset' THEN 'asset'
    WHEN 'cost_of_goods_sold' THEN 'expense'
    WHEN 'sales_discount' THEN 'expense'
    WHEN 'purchase_discount' THEN 'income'
    WHEN 'output_tax_payable' THEN 'liability'
    WHEN 'input_tax_receivable' THEN 'asset'
    WHEN 'fx_settlement_clearing' THEN 'asset'
    WHEN 'fx_realized_gain' THEN 'income'
    WHEN 'fx_realized_loss' THEN 'expense'
    WHEN 'fx_unrealized_gain' THEN 'income'
    WHEN 'fx_unrealized_loss' THEN 'expense'
    WHEN 'customer_advances' THEN 'liability'
  END;
  v_requires_control := NEW.mapping_code IN ('accounts_receivable','accounts_payable','customer_advances');
  IF v_class <> v_expected THEN
    RAISE EXCEPTION 'Account class % is invalid for mapping % (expected %)',v_class,NEW.mapping_code,v_expected;
  END IF;
  IF v_requires_control AND NOT v_control THEN
    RAISE EXCEPTION 'Mapping % requires a control account',NEW.mapping_code;
  END IF;
  RETURN NEW;
END;
$$;
COMMIT;
