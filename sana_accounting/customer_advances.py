"""Customer advance receipt and balance subledger.

Receipts are posted to the ledger-scoped customer_advances liability mapping.
Applications to receivables are deliberately handled by a separate workflow.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional
from uuid import UUID

from .account_mappings import LedgerAccountMappingService
from .cash import CashTransaction, CashTransactionService


class CustomerAdvanceError(ValueError):
    """Customer advance receipt validation or persistence failed."""


@dataclass(frozen=True)
class CustomerAdvanceReceipt:
    ledger_id: UUID
    party_id: UUID
    financial_account_id: UUID
    fiscal_period_id: UUID
    amount_minor: int
    base_amount_minor: int
    currency: str
    effective_date: date
    idempotency_key: str
    description: str
    created_by: Optional[UUID] = None
    memo: Optional[str] = None
    exchange_rate: Optional[str] = None


class CustomerAdvanceService:
    """Record customer funds not yet applied to invoices, preserving party detail."""

    def __init__(self, connection_factory: Callable[[], object],
                 cash: CashTransactionService,
                 mappings: LedgerAccountMappingService):
        self._connection_factory = connection_factory
        self._cash = cash
        self._mappings = mappings

    def receive(self, item: CustomerAdvanceReceipt, *, connection=None) -> tuple[UUID, UUID]:
        if type(item.amount_minor) is not int or item.amount_minor <= 0:
            raise CustomerAdvanceError("Advance amount must be a positive integer.")
        if type(item.base_amount_minor) is not int or item.base_amount_minor <= 0:
            raise CustomerAdvanceError("Base-currency amount must be a positive integer.")
        if len(item.currency) != 3 or not item.description.strip():
            raise CustomerAdvanceError("Currency and receipt description are required.")
        if not item.idempotency_key or len(item.idempotency_key) > 112:
            raise CustomerAdvanceError("A stable idempotency key is required.")

        owns = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute("SELECT status,base_currency,business_instance_id FROM sana_ledger WHERE id=%s FOR UPDATE",
                        (str(item.ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[0] != "open":
                raise CustomerAdvanceError("An open ledger is required.")
            cur.execute("""SELECT business_instance_id,is_active FROM sana_party
                           WHERE id=%s FOR UPDATE""", (str(item.party_id),))
            party = cur.fetchone()
            if party is None or not party[1] or str(party[0]) != str(ledger[2]):
                raise CustomerAdvanceError("An active customer party in this business instance is required.")

            cur.execute("""SELECT id,cash_transaction_id,receipt_journal_id,party_id,
                                  amount_minor,currency,effective_date
                           FROM sana_customer_advance
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(item.ledger_id), item.idempotency_key))
            prior = cur.fetchone()
            if prior:
                same = (str(prior[3]) == str(item.party_id)
                        and int(prior[4]) == item.amount_minor
                        and str(prior[5]).strip().upper() == item.currency.upper()
                        and prior[6] == item.effective_date)
                if not same:
                    raise CustomerAdvanceError("Idempotency key was used for a different customer advance.")
                if owns:
                    conn.commit()
                return UUID(str(prior[0])), UUID(str(prior[1]))

            advance_account = self._mappings.get_mapping(
                ledger_id=item.ledger_id, mapping_code="customer_advances", connection=conn)
            cash_item = CashTransaction(
                ledger_id=item.ledger_id,
                financial_account_id=item.financial_account_id,
                counter_account_id=advance_account,
                fiscal_period_id=item.fiscal_period_id,
                direction="I",
                amount_minor=item.amount_minor,
                base_amount_minor=item.base_amount_minor,
                currency=item.currency.upper(),
                effective_date=item.effective_date,
                description=item.description,
                idempotency_key="advance:" + item.idempotency_key,
                source_module="accounting",
                source_type="customer_advance_receipt",
                counterparty_party_id=item.party_id,
                created_by=item.created_by,
                memo=item.memo,
                exchange_rate=item.exchange_rate,
            )
            cash_id, journal_id = self._cash.record(cash_item, connection=conn)
            cur.execute("""INSERT INTO sana_customer_advance
                (ledger_id,party_id,cash_transaction_id,receipt_journal_id,currency,
                 amount_minor,remaining_minor,base_currency,amount_base_minor,
                 effective_date,idempotency_key,created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING id""",
                (str(item.ledger_id),str(item.party_id),str(cash_id),str(journal_id),
                 item.currency.upper(),item.amount_minor,item.amount_minor,
                 str(ledger[1]).strip().upper(),item.base_amount_minor,item.effective_date,
                 item.idempotency_key,str(item.created_by) if item.created_by else None))
            row = cur.fetchone()
            if row is None:
                raise CustomerAdvanceError("Customer advance subledger record could not be created.")
            if owns:
                conn.commit()
            return UUID(str(row[0])), cash_id
        except Exception:
            if owns:
                conn.rollback()
            raise
        finally:
            if owns:
                conn.close()

    def get_open_balance(self, *, ledger_id: UUID, party_id: UUID,
                         currency: str, connection=None) -> int:
        owns = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute("""SELECT COALESCE(SUM(remaining_minor),0)
                           FROM sana_customer_advance
                           WHERE ledger_id=%s AND party_id=%s AND currency=%s
                             AND remaining_minor>0""",
                        (str(ledger_id),str(party_id),currency.upper()))
            value = int(cur.fetchone()[0])
            if owns:
                conn.commit()
            return value
        except Exception:
            if owns:
                conn.rollback()
            raise
        finally:
            if owns:
                conn.close()
