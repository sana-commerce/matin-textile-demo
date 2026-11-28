-- Controlled, auditable identity map for SQLite-to-PostgreSQL imports.
-- This migration creates bookkeeping only; it does not import business records.
BEGIN;

CREATE TABLE IF NOT EXISTS sana_legacy_import_batch (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL REFERENCES sana_business_instance(id) ON DELETE RESTRICT,
    source_system_code VARCHAR(60) NOT NULL,
    source_schema_version VARCHAR(80),
    source_fingerprint CHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'draft'
      CHECK (status IN ('draft','validated','approved','running','completed','failed','cancelled')),
    validation_report JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by UUID REFERENCES sana_user_identity(id) ON DELETE RESTRICT,
    approved_by UUID REFERENCES sana_user_identity(id) ON DELETE RESTRICT,
    approved_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (business_instance_id,id),
    UNIQUE (business_instance_id,source_system_code,source_fingerprint),
    CHECK (length(trim(source_system_code)) > 0),
    CHECK (source_fingerprint ~ '^[0-9a-f]{64}$'),
    CHECK ((approved_at IS NULL) = (approved_by IS NULL)),
    CHECK (status <> 'completed' OR completed_at IS NOT NULL),
    CHECK (jsonb_typeof(validation_report)='object')
);
CREATE INDEX IF NOT EXISTS ix_sana_legacy_import_batch_status
  ON sana_legacy_import_batch(business_instance_id,status,created_at DESC);

CREATE TABLE IF NOT EXISTS sana_legacy_record_map (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    batch_id UUID NOT NULL,
    source_table VARCHAR(100) NOT NULL,
    source_primary_key VARCHAR(240) NOT NULL,
    target_table VARCHAR(100) NOT NULL,
    target_id UUID NOT NULL,
    source_payload_sha256 CHAR(64) NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (business_instance_id,batch_id)
      REFERENCES sana_legacy_import_batch(business_instance_id,id) ON DELETE RESTRICT,
    UNIQUE (business_instance_id,batch_id,source_table,source_primary_key),
    CHECK (length(trim(source_table)) > 0),
    CHECK (length(trim(source_primary_key)) > 0),
    CHECK (length(trim(target_table)) > 0),
    CHECK (source_payload_sha256 ~ '^[0-9a-f]{64}$')
);
CREATE INDEX IF NOT EXISTS ix_sana_legacy_record_map_target
  ON sana_legacy_record_map(business_instance_id,target_table,target_id);

CREATE TABLE IF NOT EXISTS sana_legacy_import_event (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    batch_id UUID NOT NULL,
    previous_status VARCHAR(16),
    new_status VARCHAR(16) NOT NULL,
    actor_user_id UUID REFERENCES sana_user_identity(id) ON DELETE RESTRICT,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (business_instance_id,batch_id)
      REFERENCES sana_legacy_import_batch(business_instance_id,id) ON DELETE RESTRICT,
    CHECK (jsonb_typeof(details)='object')
);
CREATE INDEX IF NOT EXISTS ix_sana_legacy_import_event_history
  ON sana_legacy_import_event(business_instance_id,batch_id,occurred_at,id);

CREATE OR REPLACE FUNCTION sana_capture_legacy_import_event()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE actor UUID;
BEGIN
  actor := NULLIF(current_setting('sana.actor_user_id',true),'')::uuid;
  IF TG_OP='INSERT' THEN
    INSERT INTO sana_legacy_import_event
      (business_instance_id,batch_id,previous_status,new_status,actor_user_id)
    VALUES (NEW.business_instance_id,NEW.id,NULL,NEW.status,actor);
    RETURN NEW;
  END IF;

  IF NEW.status IS DISTINCT FROM OLD.status THEN
    IF NOT (
      (OLD.status='draft' AND NEW.status IN ('validated','cancelled')) OR
      (OLD.status='validated' AND NEW.status IN ('approved','cancelled')) OR
      (OLD.status='approved' AND NEW.status IN ('running','cancelled')) OR
      (OLD.status='running' AND NEW.status IN ('completed','failed')) OR
      (OLD.status='failed' AND NEW.status IN ('approved','cancelled'))
    ) THEN
      RAISE EXCEPTION 'Invalid legacy import batch transition: % -> %',OLD.status,NEW.status;
    END IF;
    IF NEW.status='approved' THEN
      IF NEW.approved_by IS NULL OR NEW.approved_at IS NULL THEN
        RAISE EXCEPTION 'Approval requires an approving user and timestamp';
      END IF;
    END IF;
    IF NEW.status='running' AND NEW.started_at IS NULL THEN
      RAISE EXCEPTION 'Running batch requires started_at';
    END IF;
    IF NEW.status='completed' AND NEW.completed_at IS NULL THEN
      RAISE EXCEPTION 'Completed batch requires completed_at';
    END IF;
    INSERT INTO sana_legacy_import_event
      (business_instance_id,batch_id,previous_status,new_status,actor_user_id,details)
    VALUES (NEW.business_instance_id,NEW.id,OLD.status,NEW.status,actor,
            jsonb_build_object('last_error',NEW.last_error));
  END IF;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS sana_legacy_import_batch_event_capture ON sana_legacy_import_batch;
CREATE TRIGGER sana_legacy_import_batch_event_capture
  AFTER INSERT OR UPDATE OF status ON sana_legacy_import_batch
  FOR EACH ROW EXECUTE FUNCTION sana_capture_legacy_import_event();

CREATE OR REPLACE FUNCTION sana_touch_legacy_import_batch()
RETURNS trigger LANGUAGE plpgsql AS $
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END;
$;
DROP TRIGGER IF EXISTS sana_legacy_import_batch_touch ON sana_legacy_import_batch;
CREATE TRIGGER sana_legacy_import_batch_touch
  BEFORE UPDATE ON sana_legacy_import_batch
  FOR EACH ROW EXECUTE FUNCTION sana_touch_legacy_import_batch();

CREATE OR REPLACE FUNCTION sana_reject_legacy_import_audit_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Legacy import audit records are append-only';
END;
$$;
DROP TRIGGER IF EXISTS sana_legacy_import_event_immutable ON sana_legacy_import_event;
CREATE TRIGGER sana_legacy_import_event_immutable
  BEFORE UPDATE OR DELETE ON sana_legacy_import_event
  FOR EACH ROW EXECUTE FUNCTION sana_reject_legacy_import_audit_mutation();

COMMIT;
