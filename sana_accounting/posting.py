"""Transactional double-entry journal posting for PostgreSQL DB-API connections.

The service accepts a connection factory (for example psycopg.connect). It owns
commit/rollback and never accepts floating-point monetary values.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Callable, Optional, Sequence
from uuid import UUID


class PostingError(ValueError):
    """A journal cannot be posted because a business/accounting rule failed."""


@dataclass(frozen=True)
class JournalLine:
    account_id: UUID
    currency: str
    debit_minor: int = 0
    credit_minor: int = 0
    base_debit_minor: int = 0
    base_credit_minor: int = 0
    exchange_rate: str = "1"
    party_id: Optional[UUID] = None
    organization_unit_id: Optional[UUID] = None
    memo: Optional[str] = None


def validate_lines(lines: Sequence[JournalLine]) -> None:
    if len(lines) < 2:
        raise PostingError("A journal requires at least two lines.")
    base_debit = base_credit = 0
    for index, line in enumerate(lines, start=1):
        if not line.currency or len(line.currency) != 3:
            raise PostingError(f"Line {index}: currency must be a three-letter code.")
        values = (line.debit_minor, line.credit_minor,
                  line.base_debit_minor, line.base_credit_minor)
        if any(type(value) is not int or value < 0 for value in values):
            raise PostingError(f"Line {index}: amounts must be non-negative integers.")
        try:
            rate = Decimal(str(line.exchange_rate))
        except Exception:
            raise PostingError(f"Line {index}: exchange rate must be a valid decimal.") from None
        if not rate.is_finite() or rate <= 0:
            raise PostingError(f"Line {index}: exchange rate must be positive and finite.")
        if (line.debit_minor > 0) == (line.credit_minor > 0):
            raise PostingError(f"Line {index}: specify exactly one transaction-currency side.")
        if (line.base_debit_minor > 0) == (line.base_credit_minor > 0):
            raise PostingError(f"Line {index}: specify exactly one base-currency side.")
        base_debit += line.base_debit_minor
        base_credit += line.base_credit_minor
    if base_debit != base_credit:
        raise PostingError("Journal is not balanced in ledger base currency.")


class JournalPostingService:
    """Post immutable double-entry journals with ledger/period/account checks."""

    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    def post(self, *, ledger_id: UUID, fiscal_period_id: UUID,
             journal_no: int, journal_date, source_module: str,
             description: str, lines: Sequence[JournalLine],
             idempotency_key: str, created_by: Optional[UUID] = None,
             source_type: Optional[str] = None,
             source_id: Optional[UUID] = None, connection=None) -> UUID:
        if not idempotency_key or len(idempotency_key) > 120:
            raise PostingError("A stable idempotency key (1–120 chars) is required.")
        if journal_no <= 0 or not source_module or not description:
            raise PostingError("Journal number, source module and description are required.")
        validate_lines(lines)
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            # Serialize posting against period close and concurrent duplicate requests.
            cur.execute("SELECT status, starts_on, ends_on FROM sana_fiscal_period WHERE id=%s AND ledger_id=%s FOR UPDATE",
                        (str(fiscal_period_id), str(ledger_id)))
            period = cur.fetchone()
            if period is None:
                raise PostingError("Fiscal period does not belong to this ledger.")
            if period[0] != "open":
                raise PostingError("Fiscal period is not open.")
            cur.execute("SELECT status FROM sana_ledger WHERE id=%s FOR UPDATE", (str(ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[0] != "open":
                raise PostingError("Ledger is missing or not open.")
            if not (period[1] <= journal_date <= period[2]):
                raise PostingError("Journal date is outside the selected fiscal period.")
            cur.execute("""SELECT id,fiscal_period_id,journal_no,journal_date,source_module,
                                  source_type,source_id,description,status
                           FROM sana_journal WHERE ledger_id=%s AND idempotency_key=%s""",
                        (str(ledger_id), idempotency_key))
            existing = cur.fetchone()
            if existing:
                expected_header = (
                    str(fiscal_period_id), journal_no, journal_date, source_module,
                    source_type, str(source_id) if source_id else None, description, "posted",
                )
                actual_header = (
                    str(existing[1]), int(existing[2]), existing[3], existing[4],
                    existing[5], str(existing[6]) if existing[6] else None,
                    existing[7], existing[8],
                )
                if actual_header != expected_header:
                    raise PostingError("Idempotency key was already used for a different journal header.")
                cur.execute("""SELECT account_id,party_id,organization_unit_id,currency,
                                      debit_minor,credit_minor,base_debit_minor,base_credit_minor,
                                      exchange_rate,memo
                               FROM sana_journal_line WHERE journal_id=%s ORDER BY line_no""",
                            (str(existing[0]),))
                actual_lines = cur.fetchall()
                expected_lines = [(
                    str(line.account_id),
                    str(line.party_id) if line.party_id else None,
                    str(line.organization_unit_id) if line.organization_unit_id else None,
                    line.currency.upper(), line.debit_minor, line.credit_minor,
                    line.base_debit_minor, line.base_credit_minor,
                    Decimal(str(line.exchange_rate)), line.memo,
                ) for line in lines]
                normalized_actual = [(
                    str(row[0]), str(row[1]) if row[1] else None,
                    str(row[2]) if row[2] else None, str(row[3]).strip().upper(),
                    int(row[4]), int(row[5]), int(row[6]), int(row[7]),
                    Decimal(str(row[8])), row[9],
                ) for row in actual_lines]
                if normalized_actual != expected_lines:
                    raise PostingError("Idempotency key was already used for different journal lines.")
                if owns_connection:
                    conn.commit()
                return UUID(str(existing[0]))
            account_ids = list({str(line.account_id) for line in lines})
            cur.execute("SELECT id FROM sana_account WHERE ledger_id=%s AND is_active=true AND id = ANY(%s)",
                        (str(ledger_id), account_ids))
            found = {str(row[0]) for row in cur.fetchall()}
            if found != set(account_ids):
                raise PostingError("Every journal account must be active and belong to this ledger.")
            cur.execute(
                """INSERT INTO sana_journal
                   (ledger_id, fiscal_period_id, journal_no, journal_date, source_module,
                    source_type, source_id, description, status, idempotency_key, created_by)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'draft',%s,%s) RETURNING id""",
                (str(ledger_id), str(fiscal_period_id), journal_no, journal_date,
                 source_module, source_type, str(source_id) if source_id else None,
                 description, idempotency_key, str(created_by) if created_by else None))
            journal_id = UUID(str(cur.fetchone()[0]))
            for number, line in enumerate(lines, start=1):
                cur.execute(
                    """INSERT INTO sana_journal_line
                       (journal_id,line_no,account_id,party_id,organization_unit_id,currency,
                        debit_minor,credit_minor,base_debit_minor,base_credit_minor,exchange_rate,memo)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (str(journal_id), number, str(line.account_id),
                     str(line.party_id) if line.party_id else None,
                     str(line.organization_unit_id) if line.organization_unit_id else None,
                     line.currency.upper(), line.debit_minor, line.credit_minor,
                     line.base_debit_minor, line.base_credit_minor,
                     line.exchange_rate, line.memo))
            cur.execute("""UPDATE sana_journal SET status='posted', posted_by=%s, posted_at=now()
                           WHERE id=%s AND status='draft'""",
                        (str(created_by) if created_by else None, str(journal_id)))
            if cur.rowcount != 1:
                raise PostingError("Journal could not transition to posted.")
            if owns_connection:
                conn.commit()
            return journal_id
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
