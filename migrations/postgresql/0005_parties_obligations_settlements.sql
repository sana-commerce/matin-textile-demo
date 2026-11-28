-- SANA shared party registry, receivable/payable obligations and cash settlement ledger.
-- Cash allocation is settlement; cheque allocation is earmarking only until cleared.
BEGIN;

CREATE TABLE IF NOT EXISTS sana_party (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    party_kind VARCHAR(16) NOT NULL CHECK (party_kind IN ('person','organization')),
    display_name VARCHAR(200) NOT NULL,
    legal_name VARCHAR(240),
    primary_phone VARCHAR(40),
    primary_email VARCHAR(254),
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (length(trim(display_name)) > 0),
    UNIQUE (business_instance_id, id)
);

CREATE TABLE IF NOT EXISTS sana_obligation (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
    party_id UUID NOT NULL REFERENCES sana_party(id) ON DELETE RESTRICT,
    direction VARCHAR(12) NOT NULL CHECK (direction IN ('receivable','payable')),
    document_type VARCHAR(60) NOT NULL,
    document_id UUID,
    document_number VARCHAR(100),
    description TEXT NOT NULL,
    issue_date DATE NOT NULL,
    due_date DATE,
    currency CHAR(3) NOT NULL,
    amount_minor NUMERIC(20,0) NOT NULL CHECK (amount_minor > 0),
    settled_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (settled_minor >= 0),
    status VARCHAR(20) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','partially_settled','settled','cancelled')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (settled_minor <= amount_minor),
    CHECK ((status='settled' AND settled_minor=amount_minor)
        OR (status='partially_settled' AND settled_minor > 0 AND settled_minor < amount_minor)
        OR (status='open' AND settled_minor=0)
        OR status='cancelled')
);

CREATE INDEX IF NOT EXISTS ix_sana_obligation_party_due
    ON sana_obligation(ledger_id, party_id, direction, due_date, status);
CREATE INDEX IF NOT EXISTS ix_sana_obligation_document
    ON sana_obligation(document_type, document_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_sana_obligation_source
    ON sana_obligation(ledger_id, direction, document_type, document_id)
    WHERE document_id IS NOT NULL;

ALTER TABLE sana_settlement_allocation ADD COLUMN idempotency_key VARCHAR(120);
CREATE UNIQUE INDEX IF NOT EXISTS ux_sana_settlement_idempotency
    ON sana_settlement_allocation(ledger_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

-- Existing party identifiers become referentially meaningful for new data.
ALTER TABLE sana_cash_transaction
    ADD CONSTRAINT fk_sana_cash_counterparty
    FOREIGN KEY (counterparty_party_id) REFERENCES sana_party(id) ON DELETE RESTRICT
    NOT VALID;
ALTER TABLE sana_cheque
    ADD CONSTRAINT fk_sana_cheque_issuer_party
    FOREIGN KEY (issuer_party_id) REFERENCES sana_party(id) ON DELETE RESTRICT
    NOT VALID;
ALTER TABLE sana_cheque
    ADD CONSTRAINT fk_sana_cheque_received_from_party
    FOREIGN KEY (received_from_party_id) REFERENCES sana_party(id) ON DELETE RESTRICT
    NOT VALID;
ALTER TABLE sana_financial_account
    ADD CONSTRAINT fk_sana_financial_holder_party
    FOREIGN KEY (holder_party_id) REFERENCES sana_party(id) ON DELETE RESTRICT
    NOT VALID;

-- Settlement allocation is a real FK to a shared obligation, not an unverified polymorphic ID.
ALTER TABLE sana_settlement_allocation
    ADD CONSTRAINT fk_sana_settlement_obligation
    FOREIGN KEY (obligation_id) REFERENCES sana_obligation(id) ON DELETE RESTRICT
    NOT VALID;
ALTER TABLE sana_cheque_allocation
    ADD CONSTRAINT fk_sana_cheque_allocation_obligation
    FOREIGN KEY (obligation_id) REFERENCES sana_obligation(id) ON DELETE RESTRICT
    NOT VALID;


CREATE OR REPLACE FUNCTION sana_validate_obligation_scope()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ledger_business UUID; party_business UUID;
BEGIN
    SELECT business_instance_id INTO ledger_business FROM sana_ledger WHERE id=NEW.ledger_id;
    SELECT business_instance_id INTO party_business FROM sana_party WHERE id=NEW.party_id;
    IF ledger_business IS NULL OR party_business IS NULL OR ledger_business <> party_business THEN
        RAISE EXCEPTION 'Obligation party and ledger must belong to the same business instance';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS sana_obligation_scope_guard ON sana_obligation;
CREATE TRIGGER sana_obligation_scope_guard
BEFORE INSERT OR UPDATE OF ledger_id,party_id ON sana_obligation
FOR EACH ROW EXECUTE FUNCTION sana_validate_obligation_scope();

CREATE OR REPLACE FUNCTION sana_protect_obligation_balance()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.ledger_id,NEW.party_id,NEW.direction,NEW.document_type,NEW.document_id,
        NEW.currency,NEW.amount_minor) IS DISTINCT FROM
       (OLD.ledger_id,OLD.party_id,OLD.direction,OLD.document_type,OLD.document_id,
        OLD.currency,OLD.amount_minor) THEN
        RAISE EXCEPTION 'Obligation identity and original amount are immutable';
    END IF;
    IF (NEW.settled_minor,NEW.status) IS DISTINCT FROM (OLD.settled_minor,OLD.status)
       AND current_setting('sana.obligation_settlement',true) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION 'Obligation balance changes must use the settlement service';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS sana_obligation_balance_guard ON sana_obligation;
CREATE TRIGGER sana_obligation_balance_guard
BEFORE UPDATE ON sana_obligation
FOR EACH ROW EXECUTE FUNCTION sana_protect_obligation_balance();

CREATE OR REPLACE FUNCTION sana_reject_obligation_delete()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Obligations cannot be deleted; use cancellation or reversal workflows';
END;
$$;
DROP TRIGGER IF EXISTS sana_obligation_no_delete ON sana_obligation;
CREATE TRIGGER sana_obligation_no_delete
BEFORE DELETE ON sana_obligation
FOR EACH ROW EXECUTE FUNCTION sana_reject_obligation_delete();

CREATE OR REPLACE FUNCTION sana_apply_cash_settlement()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    cash_ledger UUID;
    cash_direction CHAR(1);
    cash_currency CHAR(3);
    cash_status VARCHAR(16);
    cash_amount NUMERIC(20,0);
    cash_party UUID;
    cash_allocated NUMERIC(20,0);
    obligation_ledger UUID;
    obligation_party UUID;
    obligation_direction VARCHAR(12);
    obligation_currency CHAR(3);
    obligation_amount NUMERIC(20,0);
    obligation_settled NUMERIC(20,0);
    obligation_status VARCHAR(20);
BEGIN
    SELECT ledger_id,direction,currency,status,amount_minor,counterparty_party_id
      INTO cash_ledger,cash_direction,cash_currency,cash_status,cash_amount,cash_party
      FROM sana_cash_transaction WHERE id=NEW.cash_transaction_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Cash transaction does not exist'; END IF;
    IF cash_status <> 'confirmed' THEN RAISE EXCEPTION 'Only confirmed cash transactions can settle obligations'; END IF;
    IF NEW.ledger_id <> cash_ledger OR NEW.currency <> cash_currency THEN
        RAISE EXCEPTION 'Settlement ledger/currency must match cash transaction';
    END IF;
    IF cash_party IS NOT NULL AND cash_party <> (SELECT party_id FROM sana_obligation WHERE id=NEW.obligation_id) THEN
        RAISE EXCEPTION 'Cash counterparty does not match obligation party';
    END IF;
    IF cash_direction='I' AND NEW.obligation_type <> 'receivable' THEN
        RAISE EXCEPTION 'Cash receipts can settle receivables only';
    ELSIF cash_direction='O' AND NEW.obligation_type <> 'payable' THEN
        RAISE EXCEPTION 'Cash payments can settle payables only';
    END IF;
    SELECT COALESCE(SUM(allocated_minor),0) INTO cash_allocated
      FROM sana_settlement_allocation WHERE cash_transaction_id=NEW.cash_transaction_id;
    IF cash_allocated + NEW.allocated_minor > cash_amount THEN
        RAISE EXCEPTION 'Cash settlement allocations exceed transaction amount';
    END IF;
    SELECT ledger_id,party_id,direction,currency,amount_minor,settled_minor,status
      INTO obligation_ledger,obligation_party,obligation_direction,obligation_currency,
           obligation_amount,obligation_settled,obligation_status
      FROM sana_obligation WHERE id=NEW.obligation_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Obligation does not exist'; END IF;
    IF obligation_ledger <> NEW.ledger_id OR obligation_currency <> NEW.currency THEN
        RAISE EXCEPTION 'Settlement ledger/currency must match obligation';
    END IF;
    IF obligation_direction <> NEW.obligation_type THEN
        RAISE EXCEPTION 'Settlement type does not match obligation direction';
    END IF;
    IF obligation_status NOT IN ('open','partially_settled') THEN
        RAISE EXCEPTION 'Only open obligations can be settled';
    END IF;
    IF obligation_settled + NEW.allocated_minor > obligation_amount THEN
        RAISE EXCEPTION 'Settlement exceeds obligation outstanding amount';
    END IF;
    PERFORM set_config('sana.obligation_settlement','on',true);
    UPDATE sana_obligation
       SET settled_minor=settled_minor+NEW.allocated_minor,
           status=CASE WHEN settled_minor+NEW.allocated_minor=amount_minor
                       THEN 'settled' ELSE 'partially_settled' END,
           updated_at=now()
     WHERE id=NEW.obligation_id;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_cash_settlement_guard ON sana_settlement_allocation;
CREATE TRIGGER sana_cash_settlement_guard
BEFORE INSERT ON sana_settlement_allocation
FOR EACH ROW EXECUTE FUNCTION sana_apply_cash_settlement();

CREATE OR REPLACE FUNCTION sana_validate_cheque_obligation_link()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    cheque_ledger UUID;
    cheque_currency CHAR(3);
    obligation_ledger UUID;
    obligation_currency CHAR(3);
BEGIN
    SELECT ledger_id,currency INTO cheque_ledger,cheque_currency
      FROM sana_cheque WHERE id=NEW.cheque_id FOR UPDATE;
    SELECT ledger_id,currency INTO obligation_ledger,obligation_currency
      FROM sana_obligation WHERE id=NEW.obligation_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Obligation does not exist'; END IF;
    IF NEW.ledger_id <> cheque_ledger OR NEW.ledger_id <> obligation_ledger
       OR NEW.currency <> cheque_currency OR NEW.currency <> obligation_currency THEN
        RAISE EXCEPTION 'Cheque, obligation, ledger and currency must match';
    END IF;
    IF NEW.obligation_type NOT IN ('receivable','payable') THEN
        RAISE EXCEPTION 'Cheque allocation type must be receivable or payable';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_cheque_obligation_link_guard ON sana_cheque_allocation;
CREATE TRIGGER sana_cheque_obligation_link_guard
BEFORE INSERT ON sana_cheque_allocation
FOR EACH ROW EXECUTE FUNCTION sana_validate_cheque_obligation_link();

CREATE OR REPLACE FUNCTION sana_reject_settlement_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Settlement allocations are immutable; use a compensating reversal';
END;
$$;
DROP TRIGGER IF EXISTS sana_settlement_allocation_immutable ON sana_settlement_allocation;
CREATE TRIGGER sana_settlement_allocation_immutable
BEFORE UPDATE OR DELETE ON sana_settlement_allocation
FOR EACH ROW EXECUTE FUNCTION sana_reject_settlement_mutation();

COMMIT;
