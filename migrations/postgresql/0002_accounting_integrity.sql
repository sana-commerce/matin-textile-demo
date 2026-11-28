-- SANA Accounting Core — posting integrity and immutability guards
BEGIN;

CREATE OR REPLACE FUNCTION sana_assert_posted_journal_balanced()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    target_id UUID;
    journal_status VARCHAR(16);
    debit_total NUMERIC(30,0);
    credit_total NUMERIC(30,0);
    line_count BIGINT;
BEGIN
    IF TG_TABLE_NAME = 'sana_journal' THEN
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
    ELSE
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.journal_id ELSE NEW.journal_id END;
    END IF;
    SELECT status INTO journal_status FROM sana_journal WHERE id = target_id;
    IF journal_status = 'posted' THEN
        SELECT COALESCE(SUM(base_debit_minor),0),
               COALESCE(SUM(base_credit_minor),0), COUNT(*)
          INTO debit_total, credit_total, line_count
          FROM sana_journal_line WHERE journal_id = target_id;
        IF line_count < 2 OR debit_total = 0 OR debit_total <> credit_total THEN
            RAISE EXCEPTION 'Posted journal % must have at least two lines and balanced non-zero base totals', target_id;
        END IF;
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS sana_journal_balance_check ON sana_journal;
CREATE CONSTRAINT TRIGGER sana_journal_balance_check
AFTER INSERT OR UPDATE ON sana_journal DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION sana_assert_posted_journal_balanced();

DROP TRIGGER IF EXISTS sana_journal_line_balance_check ON sana_journal_line;
CREATE CONSTRAINT TRIGGER sana_journal_line_balance_check
AFTER INSERT OR UPDATE OR DELETE ON sana_journal_line DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION sana_assert_posted_journal_balanced();

CREATE OR REPLACE FUNCTION sana_protect_posted_journal()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' AND OLD.status IN ('posted','reversed') THEN
        RAISE EXCEPTION 'Posted/reversed journals cannot be deleted';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.status IN ('posted','reversed') THEN
        IF NOT (OLD.status='posted' AND NEW.status='reversed'
                AND (to_jsonb(NEW) - 'status') = (to_jsonb(OLD) - 'status')) THEN
            RAISE EXCEPTION 'Posted journal content is immutable; use a reversal journal';
        END IF;
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_journal_immutable ON sana_journal;
CREATE TRIGGER sana_journal_immutable BEFORE UPDATE OR DELETE ON sana_journal
FOR EACH ROW EXECUTE FUNCTION sana_protect_posted_journal();

CREATE OR REPLACE FUNCTION sana_protect_posted_journal_line()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE target_id UUID;
DECLARE parent_status VARCHAR(16);
BEGIN
    target_id := CASE WHEN TG_OP='DELETE' THEN OLD.journal_id ELSE NEW.journal_id END;
    SELECT status INTO parent_status FROM sana_journal WHERE id=target_id;
    IF parent_status IN ('posted','reversed') THEN
        RAISE EXCEPTION 'Lines of posted/reversed journals are immutable';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_journal_line_immutable ON sana_journal_line;
CREATE TRIGGER sana_journal_line_immutable BEFORE INSERT OR UPDATE OR DELETE ON sana_journal_line
FOR EACH ROW EXECUTE FUNCTION sana_protect_posted_journal_line();

COMMIT;
