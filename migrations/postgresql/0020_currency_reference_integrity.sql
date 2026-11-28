BEGIN;

-- An approved rate is an accounting evidence snapshot. Corrections are new rows.
CREATE OR REPLACE FUNCTION sana_reject_approved_exchange_rate_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $func$
BEGIN
 IF OLD.status='approved' THEN
  RAISE EXCEPTION 'Approved exchange rates are immutable; record a new rate instead';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END;
$func$;

DROP TRIGGER IF EXISTS trg_sana_approved_exchange_rate_immutable ON sana_exchange_rate;
CREATE TRIGGER trg_sana_approved_exchange_rate_immutable
 BEFORE UPDATE OR DELETE ON sana_exchange_rate
 FOR EACH ROW EXECUTE FUNCTION sana_reject_approved_exchange_rate_mutation();

-- Currency identity and precision cannot be rewritten after registration.
CREATE OR REPLACE FUNCTION sana_protect_currency_definition()
RETURNS TRIGGER LANGUAGE plpgsql AS $func$
BEGIN
 IF (NEW.code,NEW.minor_unit_digits,NEW.currency_kind)
    IS DISTINCT FROM (OLD.code,OLD.minor_unit_digits,OLD.currency_kind) THEN
  RAISE EXCEPTION 'Currency code, precision and kind are immutable reference metadata';
 END IF;
 RETURN NEW;
END;
$func$;

DROP TRIGGER IF EXISTS trg_sana_currency_definition_immutable ON sana_currency;
CREATE TRIGGER trg_sana_currency_definition_immutable
 BEFORE UPDATE ON sana_currency
 FOR EACH ROW EXECUTE FUNCTION sana_protect_currency_definition();

COMMIT;
