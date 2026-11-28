-- Link an allocation reversal to an actual cash refund when funds physically move.
-- Allocation-only corrections remain valid and do not require a refund transaction.
BEGIN;

CREATE TABLE IF NOT EXISTS sana_settlement_reversal_cash_link (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
    reversal_id UUID NOT NULL UNIQUE REFERENCES sana_settlement_reversal(id) ON DELETE RESTRICT,
    cash_transaction_id UUID NOT NULL UNIQUE REFERENCES sana_cash_transaction(id) ON DELETE RESTRICT,
    linked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by UUID
);

CREATE INDEX IF NOT EXISTS ix_sana_reversal_cash_link_ledger
    ON sana_settlement_reversal_cash_link(ledger_id, linked_at);

CREATE OR REPLACE FUNCTION sana_validate_reversal_cash_link()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    reversal_ledger UUID;
    reversal_amount NUMERIC(20,0);
    reversal_obligation UUID;
    cash_ledger UUID;
    cash_amount NUMERIC(20,0);
    cash_direction CHAR(1);
    cash_status VARCHAR(16);
    cash_currency CHAR(3);
    cash_source_module VARCHAR(60);
    cash_source_type VARCHAR(60);
    cash_source_id UUID;
    cash_journal_id UUID;
    cash_journal_status VARCHAR(16);
    cash_journal_ledger UUID;
    cash_journal_source_type VARCHAR(60);
    cash_journal_source_id UUID;
    obligation_currency CHAR(3);
    obligation_party UUID;
    cash_party UUID;
    original_direction CHAR(1);
    original_party UUID;
BEGIN
    SELECT ledger_id,amount_minor,obligation_id
      INTO reversal_ledger,reversal_amount,reversal_obligation
      FROM sana_settlement_reversal WHERE id=NEW.reversal_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Settlement reversal does not exist'; END IF;

    SELECT c.ledger_id,c.amount_minor,c.direction,c.status,c.currency,c.counterparty_party_id,
           c.source_module,c.source_type,c.source_id,c.journal_id,j.status,j.ledger_id,j.source_type,j.source_id
      INTO cash_ledger,cash_amount,cash_direction,cash_status,cash_currency,cash_party,
           cash_source_module,cash_source_type,cash_source_id,cash_journal_id,cash_journal_status,
           cash_journal_ledger,cash_journal_source_type,cash_journal_source_id
      FROM sana_cash_transaction c LEFT JOIN sana_journal j ON j.id=c.journal_id
      WHERE c.id=NEW.cash_transaction_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Refund cash transaction does not exist'; END IF;

    SELECT currency,party_id INTO obligation_currency,obligation_party
      FROM sana_obligation WHERE id=reversal_obligation;

    SELECT c.direction,c.counterparty_party_id
      INTO original_direction,original_party
      FROM sana_settlement_reversal r
      JOIN sana_settlement_allocation a ON a.id=r.original_allocation_id
      JOIN sana_cash_transaction c ON c.id=a.cash_transaction_id
     WHERE r.id=NEW.reversal_id;

    IF NEW.ledger_id <> reversal_ledger OR NEW.ledger_id <> cash_ledger THEN
        RAISE EXCEPTION 'Refund link, reversal and cash transaction must share a ledger';
    END IF;
    IF cash_status <> 'confirmed' OR cash_amount <> reversal_amount
       OR cash_journal_id IS NULL OR cash_journal_status IS DISTINCT FROM 'posted'
       OR cash_journal_ledger IS DISTINCT FROM cash_ledger
       OR cash_journal_source_type IS DISTINCT FROM 'cash_transaction'
       OR cash_journal_source_id IS DISTINCT FROM NEW.cash_transaction_id THEN
        RAISE EXCEPTION 'Refund must be a confirmed cash movement with a posted journal for exactly the reversed amount';
    END IF;
    IF cash_source_module IS DISTINCT FROM 'accounting'
       OR cash_source_type IS DISTINCT FROM 'settlement_refund'
       OR cash_source_id IS DISTINCT FROM NEW.reversal_id THEN
        RAISE EXCEPTION 'Refund transaction source must identify this settlement reversal';
    END IF;
    IF cash_currency <> obligation_currency THEN
        RAISE EXCEPTION 'Refund currency must match the obligation currency';
    END IF;
    IF (original_direction='I' AND cash_direction <> 'O')
       OR (original_direction='O' AND cash_direction <> 'I') THEN
        RAISE EXCEPTION 'Refund cash direction must oppose the original settlement movement';
    END IF;
    IF original_party IS NOT NULL AND obligation_party <> original_party THEN
        RAISE EXCEPTION 'Refund counterparty must match the original settlement party';
    END IF;
    IF cash_party IS DISTINCT FROM obligation_party THEN
        RAISE EXCEPTION 'Refund transaction must identify the obligation party';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_reversal_cash_link_guard ON sana_settlement_reversal_cash_link;
CREATE TRIGGER sana_reversal_cash_link_guard
BEFORE INSERT ON sana_settlement_reversal_cash_link
FOR EACH ROW EXECUTE FUNCTION sana_validate_reversal_cash_link();

CREATE OR REPLACE FUNCTION sana_reject_reversal_cash_link_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Settlement reversal cash links are append-only';
END;
$$;
DROP TRIGGER IF EXISTS sana_reversal_cash_link_immutable ON sana_settlement_reversal_cash_link;
CREATE TRIGGER sana_reversal_cash_link_immutable
BEFORE UPDATE OR DELETE ON sana_settlement_reversal_cash_link
FOR EACH ROW EXECUTE FUNCTION sana_reject_reversal_cash_link_mutation();

COMMIT;
