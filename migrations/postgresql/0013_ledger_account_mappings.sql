-- SANA ledger-specific posting account configuration.
-- Mapping is explicit per ledger; no global or cross-business account defaults.
BEGIN;

ALTER TABLE sana_account
  ADD CONSTRAINT uq_sana_account_ledger_id UNIQUE (ledger_id,id);

CREATE TABLE IF NOT EXISTS sana_ledger_account_mapping (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL,
    mapping_code VARCHAR(40) NOT NULL CHECK (mapping_code IN (
      'accounts_receivable','accounts_payable','sales_revenue','purchase_expense',
      'inventory_asset','cost_of_goods_sold','sales_discount','purchase_discount',
      'output_tax_payable','input_tax_receivable'
    )),
    account_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (ledger_id,mapping_code),
    FOREIGN KEY (ledger_id) REFERENCES sana_ledger(id) ON DELETE RESTRICT,
    FOREIGN KEY (ledger_id,account_id)
      REFERENCES sana_account(ledger_id,id) ON DELETE RESTRICT
);

CREATE OR REPLACE FUNCTION sana_validate_ledger_account_mapping()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_class VARCHAR(20);
  v_control BOOLEAN;
  v_active BOOLEAN;
  v_expected VARCHAR(20);
  v_requires_control BOOLEAN := false;
BEGIN
  SELECT account_class,is_control,is_active
    INTO v_class,v_control,v_active
    FROM sana_account
   WHERE ledger_id=NEW.ledger_id AND id=NEW.account_id
   FOR KEY SHARE;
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
  END;
  v_requires_control := NEW.mapping_code IN ('accounts_receivable','accounts_payable');

  IF v_class <> v_expected THEN
    RAISE EXCEPTION 'Account class % is invalid for mapping % (expected %)',
      v_class,NEW.mapping_code,v_expected;
  END IF;
  IF v_requires_control AND NOT v_control THEN
    RAISE EXCEPTION 'Mapping % requires a control account',NEW.mapping_code;
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_sana_validate_ledger_account_mapping
  ON sana_ledger_account_mapping;
CREATE TRIGGER trg_sana_validate_ledger_account_mapping
BEFORE INSERT OR UPDATE OF ledger_id,mapping_code,account_id
ON sana_ledger_account_mapping
FOR EACH ROW EXECUTE FUNCTION sana_validate_ledger_account_mapping();

CREATE OR REPLACE FUNCTION sana_protect_mapped_account_definition()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.account_class,NEW.is_control,NEW.is_active)
     IS DISTINCT FROM
     (OLD.account_class,OLD.is_control,OLD.is_active)
     AND EXISTS (
       SELECT 1 FROM sana_ledger_account_mapping m
        WHERE m.ledger_id=OLD.ledger_id AND m.account_id=OLD.id
     ) THEN
    RAISE EXCEPTION 'Mapped account class/control/active state cannot change; remap it first';
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_sana_protect_mapped_account_definition ON sana_account;
CREATE TRIGGER trg_sana_protect_mapped_account_definition
BEFORE UPDATE OF account_class,is_control,is_active ON sana_account
FOR EACH ROW EXECUTE FUNCTION sana_protect_mapped_account_definition();

COMMIT;
