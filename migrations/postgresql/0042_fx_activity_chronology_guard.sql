-- Prevent backdated settlement/application activity from invalidating an active
-- period-end FX valuation snapshot. Any such activity must be dated after the
-- valuation, or the valuation must first be reversed and recalculated.
BEGIN;

CREATE OR REPLACE FUNCTION sana_guard_fx_activity_after_revaluation()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_ledger UUID;
  v_effective_date DATE;
BEGIN
  v_ledger := NULLIF(to_jsonb(NEW)->>'ledger_id','')::UUID;
  v_effective_date := NULLIF(to_jsonb(NEW)->>'effective_date','')::DATE;

  IF v_ledger IS NULL OR v_effective_date IS NULL THEN
    RAISE EXCEPTION 'FX activity requires a ledger and effective date';
  END IF;

  -- Revaluation runs cover the complete ledger's open foreign-currency
  -- population, including items that were not open (or did not yet exist)
  -- when the snapshot was taken. Therefore the chronology guard is ledger-wide.
  IF EXISTS (
    SELECT 1
      FROM sana_fx_revaluation_run r
      LEFT JOIN sana_fx_revaluation_reversal x ON x.original_run_id=r.id
     WHERE r.ledger_id=v_ledger
       AND r.as_of_date>=v_effective_date
       AND (x.id IS NULL OR x.reversal_date>r.as_of_date)
  ) THEN
    RAISE EXCEPTION USING ERRCODE='23514',
      MESSAGE='FX activity date must be later than every active revaluation date for this ledger';
  END IF;

  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_00_sana_guard_fx_settlement_chronology ON sana_fx_settlement;
CREATE TRIGGER trg_00_sana_guard_fx_settlement_chronology
 BEFORE INSERT ON sana_fx_settlement
 FOR EACH ROW EXECUTE FUNCTION sana_guard_fx_activity_after_revaluation();

DROP TRIGGER IF EXISTS trg_00_sana_guard_fx_settlement_reversal_chronology ON sana_fx_settlement_reversal;
CREATE TRIGGER trg_00_sana_guard_fx_settlement_reversal_chronology
 BEFORE INSERT ON sana_fx_settlement_reversal
 FOR EACH ROW EXECUTE FUNCTION sana_guard_fx_activity_after_revaluation();

DROP TRIGGER IF EXISTS trg_00_sana_guard_customer_advance_fx_application_chronology
 ON sana_customer_advance_fx_application;
CREATE TRIGGER trg_00_sana_guard_customer_advance_fx_application_chronology
 BEFORE INSERT ON sana_customer_advance_fx_application
 FOR EACH ROW EXECUTE FUNCTION sana_guard_fx_activity_after_revaluation();

DROP TRIGGER IF EXISTS trg_00_sana_guard_customer_advance_fx_reversal_chronology
 ON sana_customer_advance_fx_application_reversal;
CREATE TRIGGER trg_00_sana_guard_customer_advance_fx_reversal_chronology
 BEFORE INSERT ON sana_customer_advance_fx_application_reversal
 FOR EACH ROW EXECUTE FUNCTION sana_guard_fx_activity_after_revaluation();

COMMIT;
