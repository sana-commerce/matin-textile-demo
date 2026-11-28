-- Preserve the exact bank account that accepted each deposited cheque.
BEGIN;

ALTER TABLE sana_cheque
    ADD COLUMN IF NOT EXISTS deposit_financial_account_id UUID
    REFERENCES sana_financial_account(id) ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS ix_sana_cheque_deposit_account
    ON sana_cheque(ledger_id,deposit_financial_account_id,status);

CREATE OR REPLACE FUNCTION sana_validate_cheque_deposit_bank_account()
RETURNS trigger LANGUAGE plpgsql AS $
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
           OR (NEW.status IN ('deposited','cleared','bounced')
               AND bank_active IS DISTINCT FROM true) THEN
            RAISE EXCEPTION 'Cheque deposit account must be an active same-ledger bank account in the cheque currency';
        END IF;
    END IF;
    RETURN NEW;
END;
$;

DROP TRIGGER IF EXISTS sana_cheque_deposit_bank_account_guard ON sana_cheque;
CREATE TRIGGER sana_cheque_deposit_bank_account_guard
BEFORE INSERT OR UPDATE OF status,deposit_financial_account_id ON sana_cheque
FOR EACH ROW EXECUTE FUNCTION sana_validate_cheque_deposit_bank_account();

COMMIT;
