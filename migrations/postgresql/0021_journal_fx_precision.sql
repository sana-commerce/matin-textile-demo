BEGIN;

-- Match journal-line FX precision to the approved exchange-rate registry.
ALTER TABLE sana_journal_line
 ALTER COLUMN exchange_rate TYPE NUMERIC(30,12);

COMMIT;
