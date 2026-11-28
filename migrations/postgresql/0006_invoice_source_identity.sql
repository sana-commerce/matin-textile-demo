-- SANA invoice source identity: distinguish sales and purchase documents.
BEGIN;

ALTER TABLE sana_obligation
    ADD COLUMN IF NOT EXISTS source_module VARCHAR(40) NOT NULL DEFAULT 'legacy';

DROP INDEX IF EXISTS ux_sana_obligation_source;
CREATE UNIQUE INDEX ux_sana_obligation_source
    ON sana_obligation(ledger_id, source_module, direction, document_type, document_id)
    WHERE document_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_sana_obligation_source_module
    ON sana_obligation(source_module, document_type, document_id);

COMMIT;
