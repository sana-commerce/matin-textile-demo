"""Append-only compensating reversals for settlement allocations."""
from __future__ import annotations
from typing import Callable, Optional
from uuid import UUID

class SettlementReversalError(ValueError):
    """A settlement reversal violates accounting rules."""

class SettlementReversalService:
    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    def reverse(self, *, ledger_id: UUID, allocation_id: UUID, amount_minor: int,
                reason: str, idempotency_key: str,
                created_by: Optional[UUID] = None) -> UUID:
        if type(amount_minor) is not int or amount_minor <= 0:
            raise SettlementReversalError("Reversal amount must be a positive integer.")
        if not reason or not reason.strip():
            raise SettlementReversalError("A reason is required for audit history.")
        if not idempotency_key or len(idempotency_key) > 120:
            raise SettlementReversalError("A stable idempotency key is required.")
        conn = self._connection_factory()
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
            conn.commit()
            return reversal_id
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
