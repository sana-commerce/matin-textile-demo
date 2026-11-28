"""Append-only compensating reversals for settlement allocations."""
from __future__ import annotations
from typing import Callable, Optional
from uuid import UUID
from dataclasses import replace
from .cash import CashTransaction, CashTransactionService

class SettlementReversalError(ValueError):
    """A settlement reversal violates accounting rules."""

class SettlementReversalService:
    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    def reverse(self, *, ledger_id: UUID, allocation_id: UUID, amount_minor: int,
                reason: str, idempotency_key: str,
                created_by: Optional[UUID] = None, connection=None) -> UUID:
        if type(amount_minor) is not int or amount_minor <= 0:
            raise SettlementReversalError("Reversal amount must be a positive integer.")
        if not reason or not reason.strip():
            raise SettlementReversalError("A reason is required for audit history.")
        if not idempotency_key or len(idempotency_key) > 120:
            raise SettlementReversalError("A stable idempotency key is required.")
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute("""SELECT id,original_allocation_id,obligation_id,amount_minor,reason
                           FROM sana_settlement_reversal
                           WHERE ledger_id=%s AND idempotency_key=%s""",
                        (str(ledger_id), idempotency_key))
            prior = cur.fetchone()
            if prior:
                if (str(prior[1]) != str(allocation_id)
                    or int(prior[3]) != amount_minor
                    or str(prior[4]) != reason.strip()):
                    raise SettlementReversalError("Idempotency key was already used for a different reversal.")
                cur.execute("SELECT obligation_id FROM sana_settlement_allocation WHERE id=%s AND ledger_id=%s",
                            (str(allocation_id), str(ledger_id)))
                original = cur.fetchone()
                if original is None or str(prior[2]) != str(original[0]):
                    raise SettlementReversalError("Idempotency key does not match the original allocation.")
                if owns_connection:
                    conn.commit()
                return UUID(str(prior[0]))
            cur.execute("""SELECT obligation_id FROM sana_settlement_allocation
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(allocation_id), str(ledger_id)))
            allocation = cur.fetchone()
            if allocation is None:
                raise SettlementReversalError("Original allocation was not found in this ledger.")
            cur.execute("""INSERT INTO sana_settlement_reversal
                (ledger_id,original_allocation_id,obligation_id,amount_minor,
                 reason,idempotency_key,created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (ledger_id,idempotency_key) DO NOTHING
                RETURNING id""",
                (str(ledger_id),str(allocation_id),str(allocation[0]),amount_minor,
                 reason.strip(),idempotency_key,str(created_by) if created_by else None))
            row = cur.fetchone()
            if row:
                reversal_id = UUID(str(row[0]))
            else:
                cur.execute("""SELECT id,original_allocation_id,obligation_id,amount_minor,reason
                               FROM sana_settlement_reversal
                               WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                            (str(ledger_id),idempotency_key))
                prior = cur.fetchone()
                if (prior is None or str(prior[1]) != str(allocation_id)
                    or str(prior[2]) != str(allocation[0]) or int(prior[3]) != amount_minor
                    or str(prior[4]) != reason.strip()):
                    raise SettlementReversalError("Idempotency key was already used for a different reversal.")
                reversal_id = UUID(str(prior[0]))
            if owns_connection:
                conn.commit()
            return reversal_id
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()

    def reverse_and_refund(self, *, ledger_id: UUID, allocation_id: UUID,
                           amount_minor: int, reason: str, idempotency_key: str,
                           refund_transaction: CashTransaction,
                           cash_service: CashTransactionService,
                           created_by: Optional[UUID] = None, connection=None) -> tuple[UUID, UUID, UUID]:
        """Reverse settlement and post the real opposite cash movement atomically."""
        if type(amount_minor) is not int or amount_minor <= 0:
            raise SettlementReversalError("Reversal amount must be a positive integer.")
        if not reason or not reason.strip():
            raise SettlementReversalError("A reason is required for audit history.")
        if not idempotency_key or len(idempotency_key) > 120:
            raise SettlementReversalError("A stable idempotency key is required.")
        if refund_transaction.ledger_id != ledger_id or refund_transaction.amount_minor != amount_minor:
            raise SettlementReversalError("Refund transaction ledger and amount must match the reversal.")
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute("SELECT status FROM sana_ledger WHERE id=%s FOR UPDATE", (str(ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[0] != "open":
                raise SettlementReversalError("An open ledger is required for a refund.")
            cur.execute("""SELECT a.obligation_id,c.direction,c.currency,o.party_id,o.currency,o.status
                           FROM sana_settlement_allocation a
                           JOIN sana_cash_transaction c ON c.id=a.cash_transaction_id
                           JOIN sana_obligation o ON o.id=a.obligation_id
                           WHERE a.id=%s AND a.ledger_id=%s
                           FOR UPDATE OF a,c,o""",
                        (str(allocation_id), str(ledger_id)))
            original = cur.fetchone()
            if original is None:
                raise SettlementReversalError("Original allocation was not found in this ledger.")
            obligation_id, original_direction, original_currency, party_id, obligation_currency, obligation_status = original
            expected_direction = "O" if original_direction == "I" else "I"
            if refund_transaction.direction != expected_direction:
                raise SettlementReversalError("Refund direction must oppose the original cash movement.")
            if refund_transaction.currency.upper() != str(obligation_currency).strip().upper():
                raise SettlementReversalError("Refund currency must match the obligation currency.")
            if (refund_transaction.counterparty_party_id is None
                or str(refund_transaction.counterparty_party_id) != str(party_id)):
                raise SettlementReversalError("Refund must identify the original obligation party.")
            if str(original_currency).strip().upper() != str(obligation_currency).strip().upper():
                raise SettlementReversalError("Original settlement currency does not match the obligation.")
            if obligation_status == "cancelled":
                raise SettlementReversalError("A cancelled obligation cannot be settlement-reversed.")

            cur.execute("""SELECT id,original_allocation_id,obligation_id,amount_minor,reason
                           FROM sana_settlement_reversal
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(ledger_id), idempotency_key))
            prior = cur.fetchone()
            if prior:
                if (str(prior[1]) != str(allocation_id) or str(prior[2]) != str(obligation_id)
                    or int(prior[3]) != amount_minor or str(prior[4]) != reason.strip()):
                    raise SettlementReversalError("Idempotency key was already used for a different reversal.")
                reversal_id = UUID(str(prior[0]))
            else:
                cur.execute("""INSERT INTO sana_settlement_reversal
                    (ledger_id,original_allocation_id,obligation_id,amount_minor,
                     reason,idempotency_key,created_by)
                    VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (str(ledger_id),str(allocation_id),str(obligation_id),amount_minor,
                     reason.strip(),idempotency_key,str(created_by) if created_by else None))
                reversal_id = UUID(str(cur.fetchone()[0]))

            refund_item = replace(refund_transaction, source_module="accounting",
                                  source_type="settlement_refund", source_id=reversal_id,
                                  created_by=created_by or refund_transaction.created_by)
            cash_id, journal_id = cash_service.record(refund_item, connection=conn)
            cur.execute("""INSERT INTO sana_settlement_reversal_cash_link
                (ledger_id,reversal_id,cash_transaction_id,created_by)
                VALUES (%s,%s,%s,%s)
                ON CONFLICT (reversal_id) DO NOTHING RETURNING id""",
                (str(ledger_id),str(reversal_id),str(cash_id),
                 str(created_by) if created_by else None))
            linked = cur.fetchone()
            if linked is None:
                cur.execute("""SELECT cash_transaction_id FROM sana_settlement_reversal_cash_link
                               WHERE reversal_id=%s FOR UPDATE""", (str(reversal_id),))
                existing_link = cur.fetchone()
                if existing_link is None or str(existing_link[0]) != str(cash_id):
                    raise SettlementReversalError("This reversal is already linked to a different refund transaction.")
            if owns_connection:
                conn.commit()
            return reversal_id, cash_id, journal_id
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
