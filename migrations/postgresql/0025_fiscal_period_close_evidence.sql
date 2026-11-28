-- SANA Accounting Core — immutable fiscal-period close evidence
BEGIN;

CREATE TABLE IF NOT EXISTS sana_fiscal_period_close_snapshot (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id),
    fiscal_period_id UUID NOT NULL REFERENCES sana_fiscal_period(id),
    closed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_by UUID,
    reconciliation_passed BOOLEAN NOT NULL CHECK (reconciliation_passed),
    reconciliation_report JSONB NOT NULL,
    report_sha256 CHAR(64) NOT NULL,
    draft_journal_count INTEGER NOT NULL DEFAULT 0 CHECK (draft_journal_count = 0),
    UNIQUE (fiscal_period_id),
    UNIQUE (report_sha256)
);

CREATE INDEX IF NOT EXISTS ix_sana_period_close_ledger_time
    ON sana_fiscal_period_close_snapshot(ledger_id, closed_at);

CREATE OR REPLACE FUNCTION sana_protect_period_close_snapshot()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Fiscal-period close evidence is immutable';
END;
$$;

DROP TRIGGER IF EXISTS sana_period_close_snapshot_immutable
    ON sana_fiscal_period_close_snapshot;
CREATE TRIGGER sana_period_close_snapshot_immutable
BEFORE UPDATE OR DELETE ON sana_fiscal_period_close_snapshot
FOR EACH ROW EXECUTE FUNCTION sana_protect_period_close_snapshot();

COMMIT;
