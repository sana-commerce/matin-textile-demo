BEGIN;
CREATE TABLE IF NOT EXISTS sana_legacy_source_snapshot (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 business_instance_id UUID NOT NULL,
 batch_id UUID NOT NULL,
 source_system VARCHAR(80) NOT NULL,
 source_entity VARCHAR(80) NOT NULL,
 source_record_id VARCHAR(160) NOT NULL,
 source_checksum CHAR(64) NOT NULL,
 source_payload JSONB NOT NULL,
 captured_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 FOREIGN KEY (business_instance_id,batch_id)
  REFERENCES sana_legacy_import_batch(business_instance_id,id) ON DELETE RESTRICT,
 UNIQUE (business_instance_id,source_system,source_entity,source_record_id,source_checksum),
 CHECK (source_checksum ~ '^[0-9a-f]{64}$'),
 CHECK (jsonb_typeof(source_payload)='object')
);
CREATE INDEX IF NOT EXISTS ix_sana_legacy_snapshot_batch
 ON sana_legacy_source_snapshot(business_instance_id,batch_id,source_entity);
CREATE OR REPLACE FUNCTION sana_reject_legacy_snapshot_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Legacy source snapshots are immutable'; END;
$$;
DROP TRIGGER IF EXISTS sana_legacy_source_snapshot_immutable ON sana_legacy_source_snapshot;
CREATE TRIGGER sana_legacy_source_snapshot_immutable
 BEFORE UPDATE OR DELETE ON sana_legacy_source_snapshot
 FOR EACH ROW EXECUTE FUNCTION sana_reject_legacy_snapshot_mutation();
COMMIT;
