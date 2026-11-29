"""Append-only reversal workflow for period-end FX revaluation runs."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional
from uuid import UUID, uuid4

from .posting import JournalLine, JournalPostingService


class FXRevaluationReversalError(ValueError):
    """An FX revaluation run cannot be safely reversed."""


@dataclass(frozen=True)
class FXRevaluationReversalResult:
    reversal_id: UUID
    original_run_id: UUID
    reversal_journal_id: Optional[UUID]
    item_count: int
    already_reversed: bool


class FXRevaluationReversalService:
    """Reverse one complete revaluation run, never individual snapshot rows.

    A reversal is permitted only while every affected open item still has the
    exact outstanding amount and carrying value produced by the original run.
    Later settlement or revaluation activity therefore blocks historical edits.
    """

    def __init__(self, connection_factory: Callable[[], object],
                 journal_service: JournalPostingService):
        self._connection_factory = connection_factory
        self._journals = journal_service

    def reverse(self, *, ledger_id: UUID, original_run_id: UUID,
                fiscal_period_id: UUID, reversal_date: date, reason: str,
                idempotency_key: str, created_by: Optional[UUID] = None,
                connection=None) -> FXRevaluationReversalResult:
        if not isinstance(reversal_date, date):
            raise FXRevaluationReversalError("A valid reversal date is required.")
        if not reason or not reason.strip():
            raise FXRevaluationReversalError("A reason is required for the audit trail.")
        if not idempotency_key or len(idempotency_key) > 96:
            raise FXRevaluationReversalError("A stable reversal idempotency key of at most 96 characters is required.")

        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            # Global lock order: fiscal period, ledger, then revaluation run.
            cur.execute("""SELECT status,starts_on,ends_on FROM sana_fiscal_period
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(fiscal_period_id),str(ledger_id)))
            period_lock=cur.fetchone()
            if (period_lock is None or period_lock[0]!="open"
                or not period_lock[1]<=reversal_date<=period_lock[2]):
                raise FXRevaluationReversalError("An open fiscal period covering the reversal date is required.")
            cur.execute("SELECT status FROM sana_ledger WHERE id=%s FOR UPDATE",(str(ledger_id),))
            ledger_lock=cur.fetchone()
            if ledger_lock is None or ledger_lock[0]!="open":
                raise FXRevaluationReversalError("An open ledger is required.")

            cur.execute(
                """SELECT id,original_run_id,fiscal_period_id,reversal_date,reason,
                          reversal_journal_id
                   FROM sana_fx_revaluation_reversal
                   WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                (str(ledger_id), idempotency_key),
            )
            prior = cur.fetchone()
            if prior:
                expected = (str(original_run_id), str(fiscal_period_id),
                            reversal_date, reason.strip())
                actual = (str(prior[1]), str(prior[2]), prior[3], str(prior[4]))
                if actual != expected:
                    raise FXRevaluationReversalError(
                        "Idempotency key was already used for a different revaluation reversal."
                    )
                cur.execute("""SELECT
                    (SELECT COUNT(*) FROM sana_fx_revaluation_item WHERE run_id=%s)
                    +(SELECT COUNT(*) FROM sana_customer_advance_fx_revaluation_item WHERE run_id=%s)""",
                    (str(original_run_id),str(original_run_id)))
                count = int(cur.fetchone()[0])
                cur.execute("""SELECT reversal_journal_id FROM sana_fx_revaluation_reversal
                               WHERE id=%s""",(str(prior[0]),))
                stored_journal=cur.fetchone()
                if stored_journal is None or (str(stored_journal[0]) if stored_journal[0] else None)!=(str(prior[5]) if prior[5] else None):
                    raise FXRevaluationReversalError("Stored revaluation reversal journal reference is inconsistent.")
                if prior[5]:
                    cur.execute("""SELECT ledger_id,status,source_type,source_id,fiscal_period_id,journal_date
                                   FROM sana_journal WHERE id=%s""",(str(prior[5]),))
                    header=cur.fetchone()
                    if (header is None or str(header[0])!=str(ledger_id) or header[1]!="posted"
                        or header[2]!="fx_revaluation_reversal" or str(header[3])!=str(prior[0])
                        or str(header[4])!=str(fiscal_period_id) or header[5]!=reversal_date):
                        raise FXRevaluationReversalError("Stored reversal journal provenance does not match the immutable reversal record.")
                if owns_connection:
                    conn.commit()
                return FXRevaluationReversalResult(
                    UUID(str(prior[0])), UUID(str(prior[1])),
                    UUID(str(prior[5])) if prior[5] else None, count, True,
                )

            cur.execute(
                """SELECT r.journal_id,r.as_of_date,r.base_currency,
                          p.status,p.starts_on,p.ends_on
                   FROM sana_fx_revaluation_run r
                   JOIN sana_fiscal_period p ON p.id=%s AND p.ledger_id=r.ledger_id
                   WHERE r.id=%s AND r.ledger_id=%s
                   FOR UPDATE OF r""",
                (str(fiscal_period_id), str(original_run_id), str(ledger_id)),
            )
            run = cur.fetchone()
            if run is None:
                raise FXRevaluationReversalError("Original revaluation run or reversal period was not found.")
            original_journal_id, original_date, base_currency, period_status, starts_on, ends_on = run
            if period_status != "open" or not starts_on <= reversal_date <= ends_on:
                raise FXRevaluationReversalError("An open fiscal period covering the reversal date is required.")
            if reversal_date < original_date:
                raise FXRevaluationReversalError("A revaluation reversal cannot be dated before its original valuation.")

            cur.execute(
                "SELECT id FROM sana_fx_revaluation_reversal WHERE original_run_id=%s FOR UPDATE",
                (str(original_run_id),),
            )
            if cur.fetchone():
                raise FXRevaluationReversalError("This revaluation run has already been reversed.")

            # Advance allocation uses receipt-before-obligation locking; lock
            # all advance snapshots first to avoid a close/reversal deadlock.
            cur.execute("""SELECT a.id
                           FROM sana_customer_advance_fx_revaluation_item i
                           JOIN sana_customer_advance a ON a.id=i.advance_id
                           WHERE i.run_id=%s AND a.ledger_id=%s
                           ORDER BY a.id FOR UPDATE OF a""",
                        (str(original_run_id),str(ledger_id)))
            cur.fetchall()

            cur.execute(
                """SELECT i.obligation_id,i.outstanding_minor,i.carrying_base_minor,
                          i.closing_base_minor
                   FROM sana_fx_revaluation_item i
                   WHERE i.run_id=%s ORDER BY i.obligation_id FOR UPDATE""",
                (str(original_run_id),),
            )
            items = cur.fetchall()
            cur.execute(
                """SELECT advance_id,outstanding_minor,carrying_base_minor,closing_base_minor
                   FROM sana_customer_advance_fx_revaluation_item
                   WHERE run_id=%s ORDER BY advance_id FOR UPDATE""",
                (str(original_run_id),),
            )
            advance_items = cur.fetchall()
            if not items and not advance_items:
                raise FXRevaluationReversalError("The original revaluation run has no item snapshots.")

            for obligation_id, outstanding, old_carrying, new_carrying in items:
                cur.execute(
                    """SELECT amount_minor-settled_minor,open_base_carrying_minor
                       FROM sana_obligation WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                    (str(obligation_id), str(ledger_id)),
                )
                current = cur.fetchone()
                if (current is None or int(current[0]) != int(outstanding)
                    or current[1] is None or int(current[1]) != int(new_carrying)):
                    raise FXRevaluationReversalError(
                        "Revaluation reversal blocked: an affected open item has later settlement, "
                        "revaluation, or carrying-balance activity."
                    )

            for advance_id, outstanding, old_carrying, new_carrying in advance_items:
                cur.execute("""SELECT a.amount_minor,a.open_base_carrying_minor,
                                      COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application
                                                WHERE advance_id=a.id),0)
                                      - COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application_reversal
                                                  WHERE advance_id=a.id),0)
                               FROM sana_customer_advance a
                               WHERE a.id=%s AND a.ledger_id=%s FOR UPDATE""",
                            (str(advance_id),str(ledger_id)))
                current=cur.fetchone()
                if (current is None or int(current[0])-int(current[2])!=int(outstanding)
                    or current[1] is None or int(current[1])!=int(new_carrying)):
                    raise FXRevaluationReversalError(
                        "Revaluation reversal blocked: a customer advance has later allocation, "
                        "reversal, revaluation, or carrying-balance activity."
                    )

            reversal_id = uuid4()
            reversal_journal_id = None
            if original_journal_id is not None:
                cur.execute(
                    """SELECT ledger_id,status,source_type,source_id
                       FROM sana_journal WHERE id=%s""",
                    (str(original_journal_id),),
                )
                original_header = cur.fetchone()
                if (original_header is None or str(original_header[0]) != str(ledger_id)
                    or original_header[1] != "posted"
                    or original_header[2] != "fx_revaluation"
                    or str(original_header[3]) != str(original_run_id)):
                    raise FXRevaluationReversalError("Original revaluation journal is not a valid posted journal.")

                cur.execute(
                    """SELECT account_id,party_id,organization_unit_id,currency,
                              debit_minor,credit_minor,base_debit_minor,base_credit_minor,
                              exchange_rate,memo
                       FROM sana_journal_line WHERE journal_id=%s ORDER BY line_no""",
                    (str(original_journal_id),),
                )
                source_lines = cur.fetchall()
                lines = [
                    JournalLine(
                        account_id=UUID(str(row[0])),
                        party_id=UUID(str(row[1])) if row[1] else None,
                        organization_unit_id=UUID(str(row[2])) if row[2] else None,
                        currency=str(row[3]).strip().upper(),
                        debit_minor=int(row[5]), credit_minor=int(row[4]),
                        base_debit_minor=int(row[7]), base_credit_minor=int(row[6]),
                        exchange_rate=str(row[8]),
                        memo=("Reversal: " + row[9]) if row[9] else "FX revaluation reversal",
                    )
                    for row in source_lines
                ]
                cur.execute(
                    "SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                    (str(ledger_id),),
                )
                journal_no = int(cur.fetchone()[0])
                reversal_journal_id = self._journals.post(
                    ledger_id=ledger_id, fiscal_period_id=fiscal_period_id,
                    journal_no=journal_no, journal_date=reversal_date,
                    source_module="accounting", source_type="fx_revaluation_reversal",
                    source_id=reversal_id,
                    description=f"Reversal of FX revaluation {original_date}: {reason.strip()}",
                    lines=lines,
                    idempotency_key="fx-revaluation-reversal:" + idempotency_key,
                    created_by=created_by, connection=conn,
                )

            cur.execute(
                """INSERT INTO sana_fx_revaluation_reversal
                   (id,ledger_id,original_run_id,fiscal_period_id,reversal_date,
                    reason,reversal_journal_id,idempotency_key,created_by)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (str(reversal_id), str(ledger_id), str(original_run_id),
                 str(fiscal_period_id), reversal_date, reason.strip(),
                 str(reversal_journal_id) if reversal_journal_id else None,
                 idempotency_key, str(created_by) if created_by else None),
            )
            if owns_connection:
                conn.commit()
            return FXRevaluationReversalResult(
                reversal_id, original_run_id, reversal_journal_id, len(items) + len(advance_items), False
            )
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
