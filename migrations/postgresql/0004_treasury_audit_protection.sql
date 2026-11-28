-- SANA Treasury: preserve cheque identity and custody history.
BEGIN;

CREATE OR REPLACE FUNCTION sana_reject_cheque_history_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Cheque custody events are append-only and cannot be updated or deleted';
END;
$$;

DROP TRIGGER IF EXISTS sana_cheque_event_append_only ON sana_cheque_event;
CREATE TRIGGER sana_cheque_event_append_only
BEFORE UPDATE OR DELETE ON sana_cheque_event
FOR EACH ROW EXECUTE FUNCTION sana_reject_cheque_history_mutation();

CREATE OR REPLACE FUNCTION sana_reject_cheque_delete()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Cheque records cannot be deleted; use a cancellation/return event';
END;
$$;

DROP TRIGGER IF EXISTS sana_cheque_no_delete ON sana_cheque;
CREATE TRIGGER sana_cheque_no_delete
BEFORE DELETE ON sana_cheque
FOR EACH ROW EXECUTE FUNCTION sana_reject_cheque_delete();

-- Allocation rows are historical financial decisions. A later correction must
-- be represented by a dedicated release/reversal record, never destructive edits.
CREATE OR REPLACE FUNCTION sana_reject_cheque_allocation_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Cheque allocations are immutable; use a compensating allocation event';
END;
$$;

DROP TRIGGER IF EXISTS sana_cheque_allocation_immutable ON sana_cheque_allocation;
CREATE TRIGGER sana_cheque_allocation_immutable
BEFORE UPDATE OR DELETE ON sana_cheque_allocation
FOR EACH ROW EXECUTE FUNCTION sana_reject_cheque_allocation_mutation();

COMMIT;
