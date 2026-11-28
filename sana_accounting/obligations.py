"""Shared party and receivable/payable obligation services."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional
from uuid import UUID

class ObligationError(ValueError):
    """Party, obligation or settlement validation failed."""

@dataclass(frozen=True)
class Obligation:
    ledger_id: UUID
    party_id: UUID
    direction: str
    document_type: str
    description: str
    issue_date: date
    currency: str
    amount_minor: int
    due_date: Optional[date] = None
    document_id: Optional[UUID] = None
    document_number: Optional[str] = None
    source_module: str = "manual"

class ObligationService:
    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    def create(self, item: Obligation, *, connection=None) -> UUID:
        if item.direction not in ("receivable", "payable"):
            raise ObligationError("Direction must be receivable or payable.")
        if type(item.amount_minor) is not int or item.amount_minor <= 0:
            raise ObligationError("Amount must be a positive integer in minor units.")
        if len(item.currency) != 3 or not item.description.strip() or not item.document_type.strip():
            raise ObligationError("Currency, document type and description are required.")
        if not item.source_module.strip() or len(item.source_module) > 40:
            raise ObligationError("A valid source module is required.")
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute("SELECT business_instance_id,status FROM sana_ledger WHERE id=%s FOR UPDATE",
                        (str(item.ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[1] != "open":
                raise ObligationError("An open ledger is required.")
            cur.execute("SELECT business_instance_id,is_active FROM sana_party WHERE id=%s FOR UPDATE",
                        (str(item.party_id),))
            party = cur.fetchone()
            if party is None or not party[1] or str(party[0]) != str(ledger[0]):
                raise ObligationError("Party must be active and belong to the same business instance.")

            if item.document_id:
                cur.execute("""SELECT id,party_id,amount_minor,currency,issue_date,due_date
                               FROM sana_obligation
                               WHERE ledger_id=%s AND source_module=%s AND direction=%s
                                 AND document_type=%s AND document_id=%s FOR UPDATE""",
                            (str(item.ledger_id),item.source_module,item.direction,
                             item.document_type,str(item.document_id)))
                existing = cur.fetchone()
                if existing:
                    same = (str(existing[1]) == str(item.party_id)
                            and int(existing[2]) == item.amount_minor
                            and str(existing[3]).strip().upper() == item.currency.upper()
                            and existing[4] == item.issue_date and existing[5] == item.due_date)
                    if not same:
                        raise ObligationError("The source document already has a different obligation snapshot.")
                    if owns_connection:
                        conn.commit()
                    return UUID(str(existing[0]))

            cur.execute("""INSERT INTO sana_obligation
                (ledger_id,party_id,direction,document_type,document_id,document_number,
                 description,issue_date,due_date,currency,amount_minor,source_module)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (ledger_id,source_module,direction,document_type,document_id)
                    WHERE document_id IS NOT NULL DO NOTHING
                RETURNING id""",
                (str(item.ledger_id),str(item.party_id),item.direction,item.document_type,
                 str(item.document_id) if item.document_id else None,item.document_number,
                 item.description,item.issue_date,item.due_date,item.currency.upper(),
                 item.amount_minor,item.source_module))
            inserted = cur.fetchone()
            if inserted:
                obligation_id = UUID(str(inserted[0]))
            elif item.document_id:
                cur.execute("""SELECT id,party_id,amount_minor,currency,issue_date,due_date
                               FROM sana_obligation
                               WHERE ledger_id=%s AND source_module=%s AND direction=%s
                                 AND document_type=%s AND document_id=%s FOR UPDATE""",
                            (str(item.ledger_id),item.source_module,item.direction,
                             item.document_type,str(item.document_id)))
                existing = cur.fetchone()
                if (existing is None or str(existing[1]) != str(item.party_id)
                    or int(existing[2]) != item.amount_minor
                    or str(existing[3]).strip().upper() != item.currency.upper()
                    or existing[4] != item.issue_date or existing[5] != item.due_date):
                    raise ObligationError("Concurrent source-document creation conflicted with a different snapshot.")
                obligation_id = UUID(str(existing[0]))
            else:
                raise ObligationError("Obligation could not be created.")
            if owns_connection:
                conn.commit()
            return obligation_id
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()

class SettlementService:
    """Allocate a confirmed cash movement against a real obligation."""
    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    def allocate_cash(self, *, ledger_id: UUID, cash_transaction_id: UUID,
                      obligation_id: UUID, allocated_minor: int,
                      idempotency_key: str, created_by: Optional[UUID] = None, connection=None) -> UUID:
        if type(allocated_minor) is not int or allocated_minor <= 0:
            raise ObligationError("Allocation must be a positive integer.")
        if not idempotency_key or len(idempotency_key)>120:
            raise ObligationError("A stable idempotency key is required.")
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur=conn.cursor()
            cur.execute("""SELECT id,cash_transaction_id,obligation_id,allocated_minor FROM sana_settlement_allocation
                           WHERE ledger_id=%s AND idempotency_key=%s""",
                        (str(ledger_id),idempotency_key))
            existing=cur.fetchone()
            if existing:
                if (str(existing[1]) != str(cash_transaction_id)
                    or str(existing[2]) != str(obligation_id)
                    or int(existing[3]) != allocated_minor):
                    raise ObligationError("Idempotency key was already used for a different settlement allocation.")
                if owns_connection:
                    conn.commit()
                return UUID(str(existing[0]))
            cur.execute("""SELECT id FROM sana_obligation
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(obligation_id),str(ledger_id)))
            if cur.fetchone() is None:
                raise ObligationError("Obligation does not belong to the selected ledger.")
            cur.execute("""INSERT INTO sana_settlement_allocation
                (ledger_id,cash_transaction_id,obligation_type,obligation_id,
                 allocated_minor,currency,created_by,idempotency_key)
                SELECT %s,c.id,o.direction,%s,%s,c.currency,%s,%s
                FROM sana_cash_transaction c JOIN sana_obligation o ON o.id=%s
                WHERE c.id=%s AND c.ledger_id=%s
                RETURNING id""",
                (str(ledger_id),str(obligation_id),allocated_minor,
                 str(created_by) if created_by else None,idempotency_key,
                 str(obligation_id),str(cash_transaction_id),str(ledger_id)))
            row=cur.fetchone()
            if row is None:
                raise ObligationError("Cash transaction or obligation was not found in this ledger.")
            allocation_id=UUID(str(row[0]))
            if owns_connection:
                conn.commit()
            return allocation_id
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
