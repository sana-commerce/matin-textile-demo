-- Two-person fiscal-period close approval workflow.
BEGIN;

CREATE TABLE IF NOT EXISTS sana_fiscal_period_close_request (
    id UUID PRIMARY KEY,
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
    fiscal_period_id UUID NOT NULL REFERENCES sana_fiscal_period(id) ON DELETE RESTRICT,
    requested_by UUID NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    request_reason TEXT NOT NULL CHECK (length(trim(request_reason)) > 0),
    reconciliation_report JSONB NOT NULL,
    report_sha256 CHAR(64) NOT NULL,
    idempotency_key VARCHAR(120) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','approved','rejected','cancelled')),
    decided_by UUID,
    decided_at TIMESTAMPTZ,
    decision_reason TEXT,
    close_snapshot_id UUID REFERENCES sana_fiscal_period_close_snapshot(id) ON DELETE RESTRICT,
    UNIQUE (ledger_id,idempotency_key),
    CHECK ((status='pending' AND decided_by IS NULL AND decided_at IS NULL)
        OR (status<>'pending' AND decided_by IS NOT NULL AND decided_at IS NOT NULL)),
    CHECK (status<>'approved' OR close_snapshot_id IS NOT NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_sana_period_close_one_pending
    ON sana_fiscal_period_close_request(fiscal_period_id) WHERE status='pending';

CREATE TABLE IF NOT EXISTS sana_fiscal_period_close_event (
    id UUID PRIMARY KEY,
    request_id UUID NOT NULL REFERENCES sana_fiscal_period_close_request(id) ON DELETE RESTRICT,
    event_type VARCHAR(24) NOT NULL CHECK (event_type IN ('requested','approved','rejected','cancelled')),
    actor_user_id UUID NOT NULL,
    event_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reason TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS ix_sana_period_close_event_request
    ON sana_fiscal_period_close_event(request_id,event_at);

CREATE OR REPLACE FUNCTION sana_validate_period_close_request_transition()
RETURNS trigger LANGUAGE plpgsql AS $function$
DECLARE
    v_snapshot_ledger UUID;
    v_snapshot_period UUID;
BEGIN
    IF (NEW.id,NEW.ledger_id,NEW.fiscal_period_id,NEW.requested_by,NEW.requested_at,
        NEW.request_reason,NEW.reconciliation_report,NEW.report_sha256,NEW.idempotency_key)
       IS DISTINCT FROM
       (OLD.id,OLD.ledger_id,OLD.fiscal_period_id,OLD.requested_by,OLD.requested_at,
        OLD.request_reason,OLD.reconciliation_report,OLD.report_sha256,OLD.idempotency_key) THEN
        RAISE EXCEPTION 'Fiscal-period close request evidence is immutable';
    END IF;
    IF OLD.status<>'pending' OR NEW.status NOT IN ('approved','rejected','cancelled') THEN
        RAISE EXCEPTION 'Invalid fiscal-period close request transition';
    END IF;
    IF NEW.decided_by IS NULL OR NEW.decided_at IS NULL THEN
        RAISE EXCEPTION 'A close request decision requires actor and timestamp';
    END IF;
    IF NEW.decided_by IS NOT DISTINCT FROM NEW.requested_by THEN
        RAISE EXCEPTION 'Requester cannot approve or reject their own close request';
    END IF;
    IF NEW.status='approved' AND NEW.close_snapshot_id IS NULL THEN
        RAISE EXCEPTION 'An approved close request must reference close evidence';
    END IF;
    IF NEW.status<>'approved' AND NEW.close_snapshot_id IS NOT NULL THEN
        RAISE EXCEPTION 'Only an approved request may reference close evidence';
    END IF;
    IF NEW.status='approved' THEN
        SELECT ledger_id,fiscal_period_id INTO v_snapshot_ledger,v_snapshot_period
        FROM sana_fiscal_period_close_snapshot WHERE id=NEW.close_snapshot_id;
        IF NOT FOUND OR v_snapshot_ledger IS DISTINCT FROM NEW.ledger_id
           OR v_snapshot_period IS DISTINCT FROM NEW.fiscal_period_id THEN
            RAISE EXCEPTION 'Close evidence must match the approved ledger and fiscal period';
        END IF;
    END IF;
    RETURN NEW;
END;
$function$;

DROP TRIGGER IF EXISTS trg_sana_validate_period_close_request
    ON sana_fiscal_period_close_request;
CREATE TRIGGER trg_sana_validate_period_close_request
BEFORE UPDATE ON sana_fiscal_period_close_request
FOR EACH ROW EXECUTE FUNCTION sana_validate_period_close_request_transition();

CREATE OR REPLACE FUNCTION sana_reject_period_close_event_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Fiscal-period close events are append-only';
END;
$$;
DROP TRIGGER IF EXISTS trg_sana_period_close_event_immutable
    ON sana_fiscal_period_close_event;
CREATE TRIGGER trg_sana_period_close_event_immutable
BEFORE UPDATE OR DELETE ON sana_fiscal_period_close_event
FOR EACH ROW EXECUTE FUNCTION sana_reject_period_close_event_mutation();

COMMIT;
