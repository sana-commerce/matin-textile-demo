-- A cheque is fully accounted when its proceeds are split between receivables and a customer advance.
BEGIN;

CREATE OR REPLACE FUNCTION sana_require_accounted_cheque_clearing()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    cleared_cash_id UUID;
    allocated_receivable NUMERIC(20,0);
    residual_advance NUMERIC(20,0);
    v_cash_journal UUID;
BEGIN
    IF OLD.status IS DISTINCT FROM 'cleared' AND NEW.status='cleared' THEN
        SELECT c.id,c.journal_id INTO cleared_cash_id,v_cash_journal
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
           AND o.party_id=NEW.received_from_party_id
           AND o.direction='receivable';

        SELECT COALESCE(SUM(a.amount_minor),0)
          INTO residual_advance
          FROM sana_customer_advance a
         WHERE a.ledger_id=NEW.ledger_id
           AND a.cash_transaction_id=cleared_cash_id
           AND a.receipt_journal_id=v_cash_journal
           AND a.party_id=NEW.received_from_party_id
           AND a.currency=NEW.currency;

        IF allocated_receivable+residual_advance <> NEW.amount_minor THEN
            RAISE EXCEPTION 'Cheque proceeds must be fully accounted as same-customer receivables and/or customer advance';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

COMMIT;
