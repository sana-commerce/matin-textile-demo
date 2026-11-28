BEGIN;

ALTER TABLE sana_sales_invoice
 ADD COLUMN base_currency CHAR(3),
 ADD COLUMN currency_minor_unit_digits SMALLINT,
 ADD COLUMN base_currency_minor_unit_digits SMALLINT,
 ADD COLUMN exchange_rate_id UUID REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
 ADD COLUMN exchange_rate NUMERIC(30,12),
 ADD COLUMN fx_rounding_mode VARCHAR(24),
 ADD COLUMN base_subtotal_minor NUMERIC(20,0),
 ADD COLUMN base_discount_minor NUMERIC(20,0),
 ADD COLUMN base_tax_minor NUMERIC(20,0),
 ADD COLUMN base_total_minor NUMERIC(20,0);

ALTER TABLE sana_purchase_invoice
 ADD COLUMN base_currency CHAR(3),
 ADD COLUMN currency_minor_unit_digits SMALLINT,
 ADD COLUMN base_currency_minor_unit_digits SMALLINT,
 ADD COLUMN exchange_rate_id UUID REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
 ADD COLUMN exchange_rate NUMERIC(30,12),
 ADD COLUMN fx_rounding_mode VARCHAR(24),
 ADD COLUMN base_subtotal_minor NUMERIC(20,0),
 ADD COLUMN base_discount_minor NUMERIC(20,0),
 ADD COLUMN base_tax_minor NUMERIC(20,0),
 ADD COLUMN base_total_minor NUMERIC(20,0);

ALTER TABLE sana_sales_invoice
 ADD CONSTRAINT ck_sana_sales_invoice_base_amounts CHECK (
  (base_subtotal_minor IS NULL OR base_subtotal_minor >= 0) AND
  (base_discount_minor IS NULL OR base_discount_minor >= 0) AND
  (base_tax_minor IS NULL OR base_tax_minor >= 0) AND
  (base_total_minor IS NULL OR base_total_minor > 0) AND
  (base_total_minor IS NULL OR base_total_minor =
    base_subtotal_minor-base_discount_minor+base_tax_minor)
 );

ALTER TABLE sana_purchase_invoice
 ADD CONSTRAINT ck_sana_purchase_invoice_base_amounts CHECK (
  (base_subtotal_minor IS NULL OR base_subtotal_minor >= 0) AND
  (base_discount_minor IS NULL OR base_discount_minor >= 0) AND
  (base_tax_minor IS NULL OR base_tax_minor >= 0) AND
  (base_total_minor IS NULL OR base_total_minor > 0) AND
  (base_total_minor IS NULL OR base_total_minor =
    base_subtotal_minor-base_discount_minor+base_tax_minor)
 );

CREATE OR REPLACE FUNCTION sana_validate_invoice_currency_snapshot()
RETURNS TRIGGER LANGUAGE plpgsql AS $func$
DECLARE
 v_business_base CHAR(3);
 v_ledger_base CHAR(3);
 v_currency_digits SMALLINT;
 v_base_digits SMALLINT;
 v_rate NUMERIC(30,12);
 v_rate_id UUID;
BEGIN
 IF NEW.status <> 'posted' THEN RETURN NEW; END IF;

 SELECT bi.base_currency,l.base_currency
  INTO v_business_base,v_ledger_base
  FROM sana_business_instance bi
  JOIN sana_ledger l ON l.business_instance_id=bi.id
  WHERE bi.id=NEW.business_instance_id AND l.id=NEW.ledger_id;
 IF NOT FOUND OR v_business_base <> v_ledger_base THEN
  RAISE EXCEPTION 'Business and ledger base currencies must match before invoice posting';
 END IF;

 SELECT minor_unit_digits INTO v_currency_digits
  FROM sana_currency WHERE code=NEW.currency AND is_active;
 SELECT minor_unit_digits INTO v_base_digits
  FROM sana_currency WHERE code=v_ledger_base AND is_active;
 IF v_currency_digits IS NULL OR v_base_digits IS NULL THEN
  RAISE EXCEPTION 'Invoice and base currencies must exist and be active';
 END IF;
 IF NOT EXISTS (
  SELECT 1 FROM sana_business_currency
   WHERE business_instance_id=NEW.business_instance_id
     AND currency_code=NEW.currency AND is_enabled
 ) OR NOT EXISTS (
  SELECT 1 FROM sana_business_currency
   WHERE business_instance_id=NEW.business_instance_id
     AND currency_code=v_ledger_base AND is_enabled AND is_base
 ) THEN
  RAISE EXCEPTION 'Invoice and base currencies must be enabled for the business';
 END IF;

 IF NEW.base_currency IS DISTINCT FROM v_ledger_base
    OR NEW.currency_minor_unit_digits IS DISTINCT FROM v_currency_digits
    OR NEW.base_currency_minor_unit_digits IS DISTINCT FROM v_base_digits
    OR NEW.exchange_rate IS NULL OR NEW.exchange_rate <= 0
    OR NEW.base_subtotal_minor IS NULL OR NEW.base_discount_minor IS NULL
    OR NEW.base_tax_minor IS NULL OR NEW.base_total_minor IS NULL THEN
  RAISE EXCEPTION 'Invoice currency conversion snapshot is incomplete';
 END IF;

 IF NEW.currency = v_ledger_base THEN
  IF NEW.exchange_rate_id IS NOT NULL OR NEW.exchange_rate <> 1
     OR NEW.fx_rounding_mode IS NOT NULL THEN
   RAISE EXCEPTION 'Base-currency invoice must use rate 1 without an FX rate reference';
  END IF;
 ELSE
  IF NEW.exchange_rate_id IS NULL
     OR NEW.fx_rounding_mode NOT IN ('ROUND_HALF_UP','ROUND_HALF_EVEN','ROUND_DOWN') THEN
   RAISE EXCEPTION 'Foreign-currency invoice requires an approved rate and explicit rounding mode';
  END IF;
  SELECT id,rate INTO v_rate_id,v_rate
   FROM sana_exchange_rate
   WHERE id=NEW.exchange_rate_id
     AND business_instance_id=NEW.business_instance_id
     AND base_currency=NEW.currency AND quote_currency=v_ledger_base
     AND status='approved' AND effective_at < (NEW.issue_date + INTERVAL '1 day')
   FOR SHARE;
  IF NOT FOUND OR v_rate_id <> NEW.exchange_rate_id OR v_rate <> NEW.exchange_rate THEN
   RAISE EXCEPTION 'Invoice FX snapshot does not match an approved effective exchange rate';
  END IF;
 END IF;
 RETURN NEW;
END;
$func$;

DROP TRIGGER IF EXISTS trg_sana_sales_invoice_currency_snapshot ON sana_sales_invoice;
CREATE TRIGGER trg_sana_sales_invoice_currency_snapshot
 BEFORE INSERT OR UPDATE ON sana_sales_invoice
 FOR EACH ROW EXECUTE FUNCTION sana_validate_invoice_currency_snapshot();

DROP TRIGGER IF EXISTS trg_sana_purchase_invoice_currency_snapshot ON sana_purchase_invoice;
CREATE TRIGGER trg_sana_purchase_invoice_currency_snapshot
 BEFORE INSERT OR UPDATE ON sana_purchase_invoice
 FOR EACH ROW EXECUTE FUNCTION sana_validate_invoice_currency_snapshot();

COMMIT;
