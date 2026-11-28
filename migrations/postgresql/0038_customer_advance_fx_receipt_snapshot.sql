-- Preserve the approved FX provenance of each foreign-currency customer advance.
BEGIN;

ALTER TABLE sana_customer_advance
  ADD COLUMN IF NOT EXISTS exchange_rate_id UUID REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
  ADD COLUMN IF NOT EXISTS exchange_rate NUMERIC(30,12),
  ADD COLUMN IF NOT EXISTS rounding_mode VARCHAR(24),
  ADD COLUMN IF NOT EXISTS currency_minor_unit_digits SMALLINT,
  ADD COLUMN IF NOT EXISTS base_currency_minor_unit_digits SMALLINT;

ALTER TABLE sana_customer_advance
  ADD CONSTRAINT ck_sana_customer_advance_fx_snapshot
  CHECK (
    (exchange_rate IS NULL OR exchange_rate > 0) AND
    (rounding_mode IS NULL OR rounding_mode IN ('ROUND_HALF_UP','ROUND_HALF_EVEN','ROUND_DOWN')) AND
    (currency_minor_unit_digits IS NULL OR currency_minor_unit_digits BETWEEN 0 AND 4) AND
    (base_currency_minor_unit_digits IS NULL OR base_currency_minor_unit_digits BETWEEN 0 AND 4)
  );

CREATE OR REPLACE FUNCTION sana_round_fx_minor(v_value NUMERIC, v_mode VARCHAR)
RETURNS NUMERIC LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE v_floor NUMERIC; v_fraction NUMERIC;
BEGIN
  IF v_value < 0 THEN RAISE EXCEPTION 'FX minor-unit conversion must be non-negative'; END IF;
  IF v_mode='ROUND_HALF_UP' THEN RETURN round(v_value); END IF;
  IF v_mode='ROUND_DOWN' THEN RETURN trunc(v_value); END IF;
  IF v_mode='ROUND_HALF_EVEN' THEN
    v_floor := floor(v_value);
    v_fraction := v_value-v_floor;
    IF v_fraction < 0.5 THEN RETURN v_floor; END IF;
    IF v_fraction > 0.5 THEN RETURN v_floor+1; END IF;
    IF mod(v_floor,2)=0 THEN RETURN v_floor; ELSE RETURN v_floor+1; END IF;
  END IF;
  RAISE EXCEPTION 'Unsupported FX rounding mode';
END;
$$;

CREATE OR REPLACE FUNCTION sana_validate_customer_advance_fx_snapshot()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_business UUID; v_rate NUMERIC(30,12);
  v_currency_digits SMALLINT; v_base_digits SMALLINT;
  v_expected_base NUMERIC;
BEGIN
  SELECT l.business_instance_id INTO v_business
    FROM sana_ledger l
   WHERE l.id=NEW.ledger_id AND l.base_currency=NEW.base_currency AND l.status='open';
  IF NOT FOUND THEN RAISE EXCEPTION 'Customer advance ledger/base-currency scope is invalid'; END IF;

  SELECT minor_unit_digits INTO v_base_digits
    FROM sana_currency WHERE code=NEW.base_currency AND is_active=true;
  IF v_base_digits IS NULL THEN RAISE EXCEPTION 'Base currency precision metadata is missing'; END IF;

  IF NEW.currency=NEW.base_currency THEN
    IF NEW.exchange_rate_id IS NOT NULL OR
       (NEW.exchange_rate IS NOT NULL AND NEW.exchange_rate<>1) OR
       NEW.amount_base_minor<>NEW.amount_minor THEN
      RAISE EXCEPTION 'Base-currency advance must use a 1:1 FX snapshot';
    END IF;
    NEW.exchange_rate := 1;
    NEW.rounding_mode := COALESCE(NEW.rounding_mode,'ROUND_HALF_UP');
    NEW.currency_minor_unit_digits := v_base_digits;
    NEW.base_currency_minor_unit_digits := v_base_digits;
    RETURN NEW;
  END IF;

  IF NEW.exchange_rate_id IS NULL OR NEW.rounding_mode IS NULL OR NEW.rounding_mode NOT IN
      ('ROUND_HALF_UP','ROUND_HALF_EVEN','ROUND_DOWN') THEN
    RAISE EXCEPTION 'Foreign-currency advance requires an approved rate ID and explicit rounding mode';
  END IF;
  SELECT c.minor_unit_digits,er.rate
    INTO v_currency_digits,v_rate
    FROM sana_currency c
    JOIN sana_business_currency bc
      ON bc.currency_code=c.code AND bc.business_instance_id=v_business AND bc.is_enabled
    JOIN sana_exchange_rate er
      ON er.id=NEW.exchange_rate_id
     AND er.business_instance_id=v_business
     AND er.base_currency=NEW.currency
     AND er.quote_currency=NEW.base_currency
     AND er.status='approved'
     AND er.effective_at < (NEW.effective_date + INTERVAL '1 day')
   WHERE c.code=NEW.currency AND c.is_active=true;
  IF NOT FOUND OR v_rate IS DISTINCT FROM NEW.exchange_rate THEN
    RAISE EXCEPTION 'Customer advance FX rate must be approved, enabled, effective, and match the stored snapshot';
  END IF;
  NEW.currency_minor_unit_digits := v_currency_digits;
  NEW.base_currency_minor_unit_digits := v_base_digits;
  v_expected_base := sana_round_fx_minor(
    (NEW.amount_minor::NUMERIC / power(10::NUMERIC,v_currency_digits))
      * v_rate * power(10::NUMERIC,v_base_digits),
    NEW.rounding_mode
  );
  IF v_expected_base<>NEW.amount_base_minor THEN
    RAISE EXCEPTION 'Customer advance base carrying amount does not match the approved FX rate';
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_sana_customer_advance_fx_snapshot ON sana_customer_advance;
CREATE TRIGGER trg_sana_customer_advance_fx_snapshot
 BEFORE INSERT ON sana_customer_advance
 FOR EACH ROW EXECUTE FUNCTION sana_validate_customer_advance_fx_snapshot();

COMMIT;
