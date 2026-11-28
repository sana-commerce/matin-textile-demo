"""Read-only, multi-source party account statements.

Financial balance semantics:
* receivable increases the party's debit balance (positive);
* payable increases the party's credit balance (negative);
* cash allocations reduce the relevant outstanding balance;
* settlement reversals restore it;
* allocated cash is represented by settlement rows; unallocated confirmed
  cash becomes an advance/credit; settlement refunds pair with reversals;
* cheque custody/earmark events are memo-only and never count as cash.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable, Optional
from uuid import UUID


class PartyStatementError(ValueError):
    """Invalid party statement request."""


@dataclass(frozen=True)
class StatementEntry:
    entry_id: str
    effective_at: date
    event_type: str
    description: str
    currency: str
    amount_minor: int
    balance_delta_minor: int
    balance_minor: int
    reference_type: Optional[str] = None
    reference_id: Optional[UUID] = None
    informational: bool = False


@dataclass(frozen=True)
class PartyStatement:
    ledger_id: UUID
    party_id: UUID
    start_date: Optional[date]
    end_date: Optional[date]
    opening_balances: dict[str, int]
    closing_balances: dict[str, int]
    entries: tuple[StatementEntry, ...]


@dataclass(frozen=True)
class _Event:
    event_id: str
    effective_at: date
    sort_at: str
    event_type: str
    description: str
    currency: str
    amount_minor: int
    delta_minor: int
    reference_type: Optional[str] = None
    reference_id: Optional[UUID] = None
    informational: bool = False


def _as_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raise PartyStatementError("Database returned an invalid event date.")



def _cash_balance_delta(direction: str, amount_minor: int, allocated_minor: int,
                        status: str, source_type: Optional[str]) -> int:
    """Return only the unallocated advance effect; allocations/reversals post separately."""
    if status != "confirmed" or source_type == "settlement_refund":
        return 0
    unallocated = max(0, int(amount_minor) - int(allocated_minor))
    if direction == "I":
        return -unallocated
    if direction == "O":
        return unallocated
    raise PartyStatementError("Database returned an invalid cash direction.")


def _sort_stamp(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time()).isoformat()
    return str(value)

def _assemble(ledger_id: UUID, party_id: UUID, start_date: Optional[date],
              end_date: Optional[date], events: list[_Event]) -> PartyStatement:
    if start_date and end_date and end_date < start_date:
        raise PartyStatementError("End date cannot be earlier than start date.")
    priority = {"obligation_created": 0, "cash_movement": 1,
                "settlement_allocated": 2, "settlement_reversed": 3}
    events.sort(key=lambda e: (e.effective_at, e.sort_at,
                               priority.get(e.event_type, 4), e.event_id))
    opening: dict[str, int] = {}
    visible: list[_Event] = []
    for event in events:
        if start_date and event.effective_at < start_date:
            opening[event.currency] = opening.get(event.currency, 0) + event.delta_minor
        elif end_date is None or event.effective_at <= end_date:
            visible.append(event)

    balances = dict(opening)
    rows: list[StatementEntry] = []
    for event in visible:
        balances[event.currency] = balances.get(event.currency, 0) + event.delta_minor
        rows.append(StatementEntry(
            entry_id=event.event_id, effective_at=event.effective_at,
            event_type=event.event_type, description=event.description,
            currency=event.currency, amount_minor=event.amount_minor,
            balance_delta_minor=event.delta_minor,
            balance_minor=balances[event.currency],
            reference_type=event.reference_type, reference_id=event.reference_id,
            informational=event.informational))
    return PartyStatement(ledger_id, party_id, start_date, end_date,
                          opening, balances, tuple(rows))


class PartyStatementService:
    """Build a consolidated party timeline without mutating accounting data."""

    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    def get_statement(self, *, ledger_id: UUID, party_id: UUID,
                      start_date: Optional[date] = None,
                      end_date: Optional[date] = None,
                      currency: Optional[str] = None) -> PartyStatement:
        if start_date and end_date and end_date < start_date:
            raise PartyStatementError("End date cannot be earlier than start date.")
        if currency is not None and (len(currency) != 3 or not currency.isalpha()):
            raise PartyStatementError("Currency must be a three-letter code.")
        currency_filter = currency.upper() if currency else None
        conn = self._connection_factory()
        events: list[_Event] = []
        try:
            cur = conn.cursor()
            cur.execute("""SELECT 1 FROM sana_ledger WHERE id=%s""", (str(ledger_id),))
            if cur.fetchone() is None:
                raise PartyStatementError("Ledger was not found.")
            cur.execute("""SELECT 1 FROM sana_party p JOIN sana_ledger l
                           ON l.business_instance_id=p.business_instance_id
                           WHERE p.id=%s AND l.id=%s""",
                        (str(party_id), str(ledger_id)))
            if cur.fetchone() is None:
                raise PartyStatementError("Party does not belong to this ledger's business.")

            cur.execute("""SELECT id,direction,description,issue_date,currency,amount_minor,
                                  document_type,document_number
                           FROM sana_obligation
                           WHERE ledger_id=%s AND party_id=%s
                           ORDER BY issue_date,id""", (str(ledger_id), str(party_id)))
            for row in cur.fetchall():
                cur_id, direction, description, issued, curr, amount, doc_type, doc_no = row
                curr = str(curr).strip().upper()
                if currency_filter and curr != currency_filter:
                    continue
                amount = int(amount)
                delta = amount if direction == "receivable" else -amount
                label = "Receivable created" if direction == "receivable" else "Payable created"
                detail = f"{label}: {description}"
                if doc_no:
                    detail += f" ({doc_no})"
                events.append(_Event(str(cur_id), _as_date(issued), _sort_stamp(issued), 
                    "obligation_created", detail, curr, amount, delta,
                    "obligation", UUID(str(cur_id))))

            cur.execute("""SELECT a.id,a.allocated_minor,a.currency,a.allocated_at,
                                  o.direction,o.description,a.obligation_id
                           FROM sana_settlement_allocation a
                           JOIN sana_obligation o ON o.id=a.obligation_id
                           WHERE a.ledger_id=%s AND o.party_id=%s
                           ORDER BY a.allocated_at,a.id""",
                        (str(ledger_id), str(party_id)))
            for row in cur.fetchall():
                alloc_id, amount, curr, at, direction, desc, obligation_id = row
                curr = str(curr).strip().upper()
                if currency_filter and curr != currency_filter:
                    continue
                amount = int(amount)
                delta = -amount if direction == "receivable" else amount
                events.append(_Event(str(alloc_id), _as_date(at), _sort_stamp(at),
                    "settlement_allocated", f"Settlement allocated: {desc}",
                    curr, amount, delta, "settlement_allocation", UUID(str(alloc_id))))

            cur.execute("""SELECT r.id,r.amount_minor,o.currency,r.reversed_at,
                                  o.direction,o.description,r.obligation_id
                           FROM sana_settlement_reversal r
                           JOIN sana_obligation o ON o.id=r.obligation_id
                           WHERE r.ledger_id=%s AND o.party_id=%s
                           ORDER BY r.reversed_at,r.id""",
                        (str(ledger_id), str(party_id)))
            for row in cur.fetchall():
                reversal_id, amount, curr, at, direction, desc, obligation_id = row
                curr = str(curr).strip().upper()
                if currency_filter and curr != currency_filter:
                    continue
                amount = int(amount)
                delta = amount if direction == "receivable" else -amount
                events.append(_Event(str(reversal_id), _as_date(at), _sort_stamp(at),
                    "settlement_reversed", f"Settlement reversed: {desc}",
                    curr, amount, delta, "settlement_reversal", UUID(str(reversal_id))))

            # Cash is displayed as a separate movement, not added to the
            # obligation balance: its settlement allocation already did that.
            cur.execute("""SELECT c.id,c.direction,c.amount_minor,c.currency,c.effective_date,
                                  c.memo,c.status,c.source_type,
                                  COALESCE(a.allocated_minor,0)
                           FROM sana_cash_transaction c
                           LEFT JOIN (
                               SELECT cash_transaction_id,SUM(allocated_minor) AS allocated_minor
                               FROM sana_settlement_allocation
                               WHERE ledger_id=%s
                               GROUP BY cash_transaction_id
                           ) a ON a.cash_transaction_id=c.id
                           WHERE c.ledger_id=%s AND c.counterparty_party_id=%s
                           ORDER BY c.effective_date,c.id""",
                        (str(ledger_id), str(ledger_id), str(party_id)))
            for row in cur.fetchall():
                cash_id, direction, amount, curr, at, memo, status, source_type, allocated = row
                curr = str(curr).strip().upper()
                if currency_filter and curr != currency_filter:
                    continue
                amount, allocated = int(amount), int(allocated or 0)
                unallocated = max(0, amount - allocated)
                label = "Cash received" if direction == "I" else "Cash paid"
                if status != "confirmed":
                    label += f" ({status}; not posted)"
                if source_type:
                    label += f" · {source_type}"
                # Unallocated confirmed cash is an advance/credit on the party
                # account. Allocated cash is reflected by the settlement event.
                # A settlement refund is paired with a reversal event, so it
                # must not create a second advance/credit balance.
                delta = _cash_balance_delta(direction, amount, allocated, status, source_type)
                if unallocated:
                    label += f" · unallocated {unallocated}"
                events.append(_Event(str(cash_id), _as_date(at), _sort_stamp(at),
                    "cash_movement", f"{label}: {memo or ''}".strip(),
                    curr, amount, delta, "cash_transaction", UUID(str(cash_id)),
                    delta == 0))

            # Cheque lifecycle events are memo-only. Receiving a cheque into
            # custody is deliberately not a cash receipt or settlement.
            cur.execute("""SELECT e.id,e.event_type,e.event_at,COALESCE(e.amount_minor,c.amount_minor),
                                  COALESCE(e.currency,c.currency),e.notes,c.id
                           FROM sana_cheque_event e
                           JOIN sana_cheque c ON c.id=e.cheque_id
                           WHERE c.ledger_id=%s
                             AND (e.related_party_id=%s OR e.from_holder_party_id=%s
                                  OR e.to_holder_party_id=%s OR c.issuer_party_id=%s
                                  OR c.received_from_party_id=%s
                                  OR c.current_holder_party_id=%s)
                           ORDER BY e.event_at,e.id""",
                        (str(ledger_id), str(party_id), str(party_id), str(party_id),
                         str(party_id), str(party_id), str(party_id)))
            for row in cur.fetchall():
                event_id, event_type, at, amount, curr, notes, cheque_id = row
                curr = str(curr).strip().upper()
                if currency_filter and curr != currency_filter:
                    continue
                events.append(_Event(str(event_id), _as_date(at), _sort_stamp(at),
                    "cheque_" + str(event_type),
                    f"Cheque custody: {event_type} · {notes or ''}".strip(),
                    curr, int(amount or 0), 0, "cheque", UUID(str(cheque_id)), True))

            cur.execute("""SELECT a.id,a.allocated_minor,a.currency,a.allocated_at,
                                  o.description,a.cheque_id
                           FROM sana_cheque_allocation a
                           JOIN sana_obligation o ON o.id=a.obligation_id
                           WHERE a.ledger_id=%s AND o.party_id=%s
                           ORDER BY a.allocated_at,a.id""",
                        (str(ledger_id), str(party_id)))
            for row in cur.fetchall():
                alloc_id, amount, curr, at, desc, cheque_id = row
                curr = str(curr).strip().upper()
                if currency_filter and curr != currency_filter:
                    continue
                events.append(_Event(str(alloc_id), _as_date(at), _sort_stamp(at),
                    "cheque_earmarked",
                    f"Cheque earmarked (not settled): {desc}", curr,
                    int(amount), 0, "cheque_allocation", UUID(str(alloc_id)), True))

            return _assemble(ledger_id, party_id, start_date, end_date, events)
        except Exception:
            raise
        finally:
            conn.close()
