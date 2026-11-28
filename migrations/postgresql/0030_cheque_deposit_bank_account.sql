-- Preserve the exact bank account that accepted each deposited cheque.
BEGIN;

ALTER TABLE sana_cheque
    ADD COLUMN IF NOT EXISTS deposit_financial_account_id UUID
    REFERENCES sana_financial_account(id) ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS ix_sana_cheque_deposit_account
    ON sana_cheque(ledger_id,deposit_financial_account_id,status);

CREATE OR REPLACE FUNCTION sana_validate_cheque_deposit_bank_account()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    bank_ledger UUID;
    bank_currency CHAR(3);
    bank_kind VARCHAR(20);
    bank_active BOOLEAN;
BEGIN
    IF TG_OP='UPDATE'
       AND OLD.deposit_financial_account_id IS NOT NULL
       AND NEW.deposit_financial_account_id IS DISTINCT FROM OLD.deposit_financial_account_id THEN
        RAISE EXCEPTION 'The recorded cheque deposit bank account is immutable';
    END IF;

    IF NEW.status IN ('deposited','cleared','bounced')
       AND NEW.deposit_financial_account_id IS NULL THEN
        RAISE EXCEPTION 'A deposited, cleared or bounced cheque must retain its deposit bank account';
    END IF;

    IF NEW.deposit_financial_account_id IS NOT NULL THEN
        SELECT ledger_id,currency,account_kind,is_active
          INTO bank_ledger,bank_currency,bank_kind,bank_active
          FROM sana_financial_account
         WHERE id=NEW.deposit_financial_account_id;
        IF NOT FOUND OR bank_ledger <> NEW.ledger_id
           OR bank_currency <> NEW.currency OR bank_kind <> 'bank'
           OR (NEW.status IN ('deposited','cleared')
               AND bank_active IS DISTINCT FROM true) THEN
            RAISE EXCEPTION 'Cheque deposit account must be an active same-ledger bank account in the cheque currency';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_cheque_deposit_bank_account_guard ON sana_cheque;
CREATE TRIGGER sana_cheque_deposit_bank_account_guard
BEFORE INSERT OR UPDATE OF status,deposit_financial_account_id ON sana_cheque
FOR EACH ROW EXECUTE FUNCTION sana_validate_cheque_deposit_bank_account();

-- A cheque cannot be marked cleared unless the actual bank receipt and at
-- least one receivable allocation already exist in this same transaction.
CREATE OR REPLACE FUNCTION sana_require_accounted_cheque_clearing()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    cleared_cash_id UUID;
    allocated_receivable NUMERIC(20,0);
BEGIN
    IF OLD.status IS DISTINCT FROM 'cleared' AND NEW.status='cleared' THEN
        SELECT c.id INTO cleared_cash_id
          FROM sana_cash_transaction c
          JOIN sana_journal j ON j.id=c.journal_id AND j.status='posted'
         WHERE c.ledger_id=NEW.ledger_id
           AND c.source_module='treasury'
           AND c.source_type='cheque_clearing'
           AND c.source_id=NEW.id
           AND c.direction='I'
           AND c.status='confirmed'
           AND c.amount_minor=NEW.amount_minor
           AND c.currency=NEW.currency
           AND c.financial_account_id=NEW.deposit_financial_account_id
           AND c.counterparty_party_id IS NOT DISTINCT FROM NEW.received_from_party_id
         ORDER BY c.created_at DESC
         LIMIT 1;
        IF cleared_cash_id IS NULL THEN
            RAISE EXCEPTION 'Cheque cannot be cleared without its confirmed posted bank receipt';
        END IF;

        SELECT COALESCE(SUM(sa.allocated_minor),0)
          INTO allocated_receivable
          FROM sana_settlement_allocation sa
          JOIN sana_obligation o ON o.id=sa.obligation_id
         WHERE sa.ledger_id=NEW.ledger_id
           AND sa.cash_transaction_id=cleared_cash_id
           AND sa.currency=NEW.currency
           AND o.ledger_id=NEW.ledger_id
           AND o.direction='receivable';
        IF allocated_receivable <> NEW.amount_minor THEN
            RAISE EXCEPTION 'Cheque clearing requires full allocation of the bank receipt to receivables';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_cheque_accounted_clearing_guard ON sana_cheque;
CREATE TRIGGER sana_cheque_accounted_clearing_guard
BEFORE UPDATE OF status ON sana_cheque
FOR EACH ROW EXECUTE FUNCTION sana_require_accounted_cheque_clearing();

COMMIT;
