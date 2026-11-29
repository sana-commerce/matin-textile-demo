-- Prevent backdated settlement/application activity from invalidating an active
-- period-end FX valuation snapshot. Any such activity must be dated after the
-- valuation, or the valuation must first be reversed and recalculated.
BEGIN;

CREATE OR REPLACE FUNCTION sana_guard_fx_activity_after_revaluation()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_row JSONB := to_jsonb(NEW);
  v_ledger UUID;
  v_obligation UUID;
  v_advance UUID;
  v_effective_date DATE;
BEGIN
  v_ledger := NULLIF(v_row->>'ledger_id','')::UUID;
  v_obligation := NULLIF(v_row->>'obligation_id','')::UUID;
  v_advance := NULLIF(v_row->>'advance_id','')::UUID;
  v_effective_date := NULLIF(v_row->>'effective_date','')::DATE;

  IF v_ledger IS NULL OR v_effective_date IS NULL THEN
    RAISE EXCEPTION 'FX activity requires a ledger and effective date';
  END IF;

  IF v_obligation IS NOT NULL AND EXISTS (
    SELECT 1
      FROM sana_fx_revaluation_item i
      JOIN sana_fx_revaluation_run r ON r.id=i.run_id
      LEFT JOIN sana_fx_revaluation_reversal x ON x.original_run_id=r.id
     WHERE i.ledger_id=v_ledger
       AND i.obligation_id=v_obligation
       AND r.as_of_date>=v_effective_date
       AND (x.id IS NULL OR x.reversal_date>r.as_of_date)
  ) THEN
    RAISE EXCEPTION USING ERRCODE='23514',
      MESSAGE='FX activity date must be later than every active revaluation date for the affected obligation';
  END IF;

  IF v_advance IS NOT NULL AND EXISTS (
    SELECT 1
      FROM sana_customer_advance_fx_revaluation_item i
      JOIN sana_fx_revaluation_run r ON r.id=i.run_id
      LEFT JOIN sana_fx_revaluation_reversal x ON x.original_run_id=r.id
     WHERE i.ledger_id=v_ledger
       AND i.advance_id=v_advance
       AND r.as_of_date>=v_effective_date
       AND (x.id IS NULL OR x.reversal_date>r.as_of_date)
  ) THEN
    RAISE EXCEPTION USING ERRCODE='23514',
      MESSAGE='FX activity date must be later than every active revaluation date for the affected customer advance';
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
