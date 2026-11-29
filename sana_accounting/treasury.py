"""Cheque custody and optional settlement allocation services.

A received cheque enters business custody first. It is deliberately NOT linked
to an invoice, supplier, factory, or other obligation at receipt time.
All money values are integer minor units; every mutation is transactional.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional
from uuid import UUID


class TreasuryError(ValueError):
    """A treasury operation violates a custody or allocation rule."""


@dataclass(frozen=True)
class ChequeReceipt:
    ledger_id: UUID
    cheque_number: str
    amount_minor: int
    currency: str
    due_date: date
    received_from_party_id: UUID
    idempotency_key: str
    bank_name: Optional[str] = None
    serial_number: Optional[str] = None
    branch_name: Optional[str] = None
    account_owner_name: Optional[str] = None
    issue_date: Optional[date] = None
    issuer_party_id: Optional[UUID] = None
    custody_financial_account_id: Optional[UUID] = None
    memo: Optional[str] = None


class ChequeTreasuryService:
    """Maintain cheque custody history and explicitly requested allocations."""

    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    def receive(self, receipt: ChequeReceipt, *, actor_user_id: Optional[UUID] = None, connection=None) -> UUID:
        if receipt.amount_minor <= 0 or type(receipt.amount_minor) is not int:
            raise TreasuryError("Cheque amount must be a positive integer in minor units.")
        if not receipt.cheque_number.strip() or len(receipt.currency) != 3:
            raise TreasuryError("Cheque number and three-letter currency are required.")
        if receipt.due_date is None:
            raise TreasuryError("Cheque due date is required.")
        if not receipt.idempotency_key or len(receipt.idempotency_key) > 120:
            raise TreasuryError("A stable cheque-receipt idempotency key is required.")
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute("SELECT status FROM sana_ledger WHERE id=%s FOR UPDATE",
                        (str(receipt.ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[0] != "open":
                raise TreasuryError("An open ledger is required to receive a cheque.")
            cur.execute(
                """SELECT id,cheque_number,serial_number,bank_name,branch_name,account_owner_name,
                          issuer_party_id,received_from_party_id,amount_minor,currency,issue_date,
                          due_date,custody_financial_account_id,memo
                   FROM sana_cheque WHERE ledger_id=%s AND receipt_idempotency_key=%s""",
                (str(receipt.ledger_id), receipt.idempotency_key),
            )
            existing = cur.fetchone()
            if existing:
                expected = (
                    receipt.cheque_number.strip(), receipt.serial_number, receipt.bank_name,
                    receipt.branch_name, receipt.account_owner_name,
                    str(receipt.issuer_party_id) if receipt.issuer_party_id else None,
                    str(receipt.received_from_party_id), receipt.amount_minor,
                    receipt.currency.upper(), receipt.issue_date, receipt.due_date,
                    str(receipt.custody_financial_account_id) if receipt.custody_financial_account_id else None,
                    receipt.memo,
                )
                actual = (
                    existing[1], existing[2], existing[3], existing[4], existing[5],
                    str(existing[6]) if existing[6] else None,
                    str(existing[7]) if existing[7] else None, int(existing[8]),
                    str(existing[9]).strip().upper(), existing[10], existing[11],
                    str(existing[12]) if existing[12] else None, existing[13],
                )
                if actual != expected:
                    raise TreasuryError("Idempotency key was already used for a different cheque receipt.")
                if owns_connection:
                    conn.commit()
                return UUID(str(existing[0]))
            if receipt.custody_financial_account_id:
                cur.execute("""SELECT id FROM sana_financial_account
                               WHERE id=%s AND ledger_id=%s AND account_kind='cheque_custody'
                               AND is_active=true FOR UPDATE""",
                            (str(receipt.custody_financial_account_id), str(receipt.ledger_id)))
                if cur.fetchone() is None:
                    raise TreasuryError("Custody account must be an active cheque-custody account in this ledger.")
            cur.execute(
                """INSERT INTO sana_cheque
                   (ledger_id,cheque_number,serial_number,bank_name,branch_name,
                    account_owner_name,issuer_party_id,received_from_party_id,
                    amount_minor,currency,issue_date,due_date,current_holder_type,
                    custody_financial_account_id,status,memo,receipt_idempotency_key)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'business',%s,'in_custody',%s,%s)
                   RETURNING id""",
                (str(receipt.ledger_id), receipt.cheque_number.strip(), receipt.serial_number,
                 receipt.bank_name, receipt.branch_name, receipt.account_owner_name,
                 str(receipt.issuer_party_id) if receipt.issuer_party_id else None,
                 str(receipt.received_from_party_id), receipt.amount_minor,
                 receipt.currency.upper(), receipt.issue_date, receipt.due_date,
                 str(receipt.custody_financial_account_id) if receipt.custody_financial_account_id else None,
                 receipt.memo, receipt.idempotency_key))
            cheque_id = UUID(str(cur.fetchone()[0]))
            cur.execute(
                """INSERT INTO sana_cheque_event
                   (cheque_id,event_type,from_holder_type,to_holder_type,
                    related_party_id,amount_minor,currency,notes,actor_user_id)
                   VALUES (%s,'received',NULL,'business',%s,%s,%s,%s,%s)""",
                (str(cheque_id), str(receipt.received_from_party_id),
                 receipt.amount_minor, receipt.currency.upper(),
                 receipt.memo, str(actor_user_id) if actor_user_id else None))
            if owns_connection:
                conn.commit()
            return cheque_id
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()

    def allocate(self, *, cheque_id: UUID, obligation_type: str,
                 obligation_id: UUID, allocated_minor: int,
                 idempotency_key: str,
                 created_by: Optional[UUID] = None, connection=None) -> UUID:
        """Idempotently earmark all/part of a cheque after it enters custody.

        Earmarking is not settlement: the obligation balance remains unchanged
        until a separate cleared-cash settlement is recorded.
        """
        if type(allocated_minor) is not int or allocated_minor <= 0:
            raise TreasuryError("Allocation must be a positive integer in minor units.")
        if obligation_type not in ("receivable", "payable"):
            raise TreasuryError("Cheque allocation must target a receivable or payable.")
        if not idempotency_key or len(idempotency_key) > 120:
            raise TreasuryError("A stable cheque-allocation idempotency key is required.")
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            # Lock the cheque first so concurrent allocation attempts serialize.
            cur.execute("""SELECT ledger_id,amount_minor,currency,status
                           FROM sana_cheque WHERE id=%s FOR UPDATE""", (str(cheque_id),))
            cheque = cur.fetchone()
            if cheque is None:
                raise TreasuryError("Cheque does not exist.")
            ledger_id, amount_minor, currency, status = cheque

            # Idempotent replay is valid even if the cheque has since moved to the bank.
            cur.execute(
                """SELECT id,cheque_id,obligation_type,obligation_id,allocated_minor,currency
                   FROM sana_cheque_allocation
                   WHERE ledger_id=%s AND idempotency_key=%s""",
                (str(ledger_id), idempotency_key),
            )
            prior = cur.fetchone()
            if prior:
                expected = (str(cheque_id), obligation_type, str(obligation_id),
                            allocated_minor, str(currency).strip().upper())
                actual = (str(prior[1]), prior[2], str(prior[3]), int(prior[4]),
                          str(prior[5]).strip().upper())
                if actual != expected:
                    raise TreasuryError("Idempotency key was already used for a different cheque allocation.")
                if owns_connection:
                    conn.commit()
                return UUID(str(prior[0]))

            if status not in ("in_custody", "endorsed"):
                raise TreasuryError("Only a cheque still held by the business can be allocated.")

            # Validate target scope explicitly; the database trigger independently
            # enforces the same rule to protect non-service writes.
            cur.execute(
                """SELECT ledger_id,currency,direction,status
                   FROM sana_obligation WHERE id=%s FOR UPDATE""",
                (str(obligation_id),),
            )
            obligation = cur.fetchone()
            if obligation is None:
                raise TreasuryError("Target obligation does not exist.")
            if str(obligation[0]) != str(ledger_id):
                raise TreasuryError("Cheque and obligation must belong to the same ledger.")
            if str(obligation[1]).strip().upper() != str(currency).strip().upper():
                raise TreasuryError("Cheque and obligation currencies must match.")
            if obligation[2] != obligation_type:
                raise TreasuryError("Cheque allocation type must match the obligation direction.")
            if obligation[3] not in ("open", "partially_settled"):
                raise TreasuryError("Only open obligations can be earmarked.")

            cur.execute("""SELECT COALESCE(SUM(allocated_minor),0)
                           FROM sana_cheque_allocation WHERE cheque_id=%s""", (str(cheque_id),))
            already_allocated = int(cur.fetchone()[0])
            if already_allocated + allocated_minor > int(amount_minor):
                raise TreasuryError("Total allocations cannot exceed the cheque amount.")
            cur.execute(
                """INSERT INTO sana_cheque_allocation
                   (ledger_id,cheque_id,obligation_type,obligation_id,
                    allocated_minor,currency,created_by,idempotency_key)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (ledger_id,idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING
                   RETURNING id""",
                (str(ledger_id), str(cheque_id), obligation_type, str(obligation_id),
                 allocated_minor, currency,
                 str(created_by) if created_by else None, idempotency_key))
            inserted = cur.fetchone()
            if inserted:
                allocation_id = UUID(str(inserted[0]))
            else:
                cur.execute(
                    """SELECT id,cheque_id,obligation_type,obligation_id,allocated_minor,currency
                       FROM sana_cheque_allocation
                       WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                    (str(ledger_id), idempotency_key),
                )
                prior = cur.fetchone()
                expected = (str(cheque_id), obligation_type, str(obligation_id),
                            allocated_minor, str(currency).strip().upper())
                actual = (str(prior[1]), prior[2], str(prior[3]), int(prior[4]),
                          str(prior[5]).strip().upper()) if prior else None
                if actual != expected:
                    raise TreasuryError("Idempotency key was already used for a different cheque allocation.")
                allocation_id = UUID(str(prior[0]))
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

    def change_custody(self, *, cheque_id: UUID, new_holder_type: str,
                       new_holder_party_id: Optional[UUID] = None,
                       event_type: str = "custody_transfer",
                       bank_financial_account_id: Optional[UUID] = None,
                       reference_no: Optional[str] = None,
                       notes: Optional[str] = None,
                       actor_user_id: Optional[UUID] = None, connection=None) -> None:
        """Record an endorsement/deposit/return or custody hand-off."""
        allowed = {
            "custody_transfer": ({"in_custody", "endorsed"}, {"business", "supplier", "customer", "employee", "other"}),
            "endorsed": ({"in_custody", "endorsed"}, {"supplier", "customer", "employee", "other"}),
            "deposited": ({"in_custody", "endorsed"}, {"bank"}),
            "returned": ({"in_custody", "endorsed", "bounced"}, {"customer", "other"}),
            "cleared": ({"deposited"}, {"bank"}),
            "bounced": ({"deposited"}, {"bank"}),
            "cancelled": ({"in_custody"}, {"business"}),
        }
        if event_type not in allowed or new_holder_type not in allowed[event_type][1]:
            raise TreasuryError("Unsupported cheque custody transition.")
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute("""SELECT ledger_id,amount_minor,currency,status,current_holder_type,
                                  current_holder_party_id,deposit_financial_account_id
                           FROM sana_cheque WHERE id=%s FOR UPDATE""", (str(cheque_id),))
            cheque = cur.fetchone()
            if cheque is None:
                raise TreasuryError("Cheque does not exist.")
            ledger_id, amount, currency, old_status, old_type, old_party, deposit_account_id = cheque
            if event_type == "cleared" and deposit_account_id is None:
                raise TreasuryError("Cheque has no recorded bank deposit account.")
            if event_type == "deposited":
                if bank_financial_account_id is None:
                    raise TreasuryError("A bank financial account is required when depositing a cheque.")
                cur.execute(
                    """SELECT currency FROM sana_financial_account
                       WHERE id=%s AND ledger_id=%s AND account_kind='bank'
                         AND is_active=true FOR UPDATE""",
                    (str(bank_financial_account_id), str(ledger_id)),
                )
                bank_account = cur.fetchone()
                if bank_account is None:
                    raise TreasuryError("Deposit account must be an active bank account in the same ledger.")
                if str(bank_account[0]).strip().upper() != str(currency).strip().upper():
                    raise TreasuryError("Cheque currency must match the deposit bank account.")
            elif bank_financial_account_id is not None:
                raise TreasuryError("A bank account can only be supplied for the deposit transition.")
            if old_status not in allowed[event_type][0]:
                raise TreasuryError(f"Cannot apply {event_type} to a cheque in {old_status} state.")
            new_status = {
                "custody_transfer": "in_custody" if new_holder_type == "business" else "endorsed",
                "endorsed": "endorsed", "deposited": "deposited",
                "returned": "returned", "cleared": "cleared",
                "bounced": "bounced", "cancelled": "cancelled",
            }[event_type]
            cur.execute("SELECT set_config('sana.treasury_transition','on',true)")
            if event_type == "deposited":
                cur.execute("""UPDATE sana_cheque SET status=%s,current_holder_type=%s,
                               current_holder_party_id=%s,deposit_financial_account_id=%s
                               WHERE id=%s""",
                            (new_status, new_holder_type,
                             str(new_holder_party_id) if new_holder_party_id else None,
                             str(bank_financial_account_id), str(cheque_id)))
            else:
                cur.execute("""UPDATE sana_cheque SET status=%s,current_holder_type=%s,
                               current_holder_party_id=%s WHERE id=%s""",
                            (new_status, new_holder_type,
                             str(new_holder_party_id) if new_holder_party_id else None,
                             str(cheque_id)))
            cur.execute(
                """INSERT INTO sana_cheque_event
                   (cheque_id,event_type,from_holder_type,from_holder_party_id,
                    to_holder_type,to_holder_party_id,amount_minor,currency,
                    reference_no,notes,actor_user_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (str(cheque_id), event_type, old_type,
                 str(old_party) if old_party else None, new_holder_type,
                 str(new_holder_party_id) if new_holder_party_id else None,
                 int(amount), currency, reference_no, notes,
                 str(actor_user_id) if actor_user_id else None))
            if owns_connection:
                conn.commit()
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
