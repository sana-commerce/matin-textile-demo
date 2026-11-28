"""Transactional fiscal-period close gated by FX subledger/GL reconciliation.

The service does not generate adjusting journals. It locks the period, checks
that no draft journals remain, runs the read-only reconciliation in the same
transaction, stores immutable evidence, and only then closes the period.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
import hashlib
import json
from typing import Callable, Optional
from uuid import UUID

from .fx_reconciliation import (
    FXControlReconciliationReport,
    FXControlReconciliationService,
)


class FiscalPeriodCloseError(ValueError):
    """A fiscal period cannot be closed safely."""


@dataclass(frozen=True)
class FiscalPeriodCloseResult:
    ledger_id: UUID
    fiscal_period_id: UUID
    closed: bool
    already_closed: bool
    reconciliation_passed: bool
    snapshot_sha256: str
    report: Optional[FXControlReconciliationReport] = None


def _json_default(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Unsupported value in close report: {type(value).__name__}")


class FiscalPeriodCloseService:
    """Close a period only after all configured control checks pass."""

    def __init__(self, connection_factory: Callable[[], object],
                 reconciliation: Optional[FXControlReconciliationService] = None):
        self._connection_factory = connection_factory
        self._reconciliation = reconciliation or FXControlReconciliationService(connection_factory)

    def close(self, *, ledger_id: UUID, fiscal_period_id: UUID,
              closed_by: Optional[UUID] = None, connection=None) -> FiscalPeriodCloseResult:
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            # Keep the same period-first lock order used by journal posting.
            cur.execute(
                """SELECT ledger_id,starts_on,ends_on,status
                   FROM sana_fiscal_period
                   WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                (str(fiscal_period_id), str(ledger_id)),
            )
            period = cur.fetchone()
            if period is None:
                raise FiscalPeriodCloseError("Fiscal period does not belong to this ledger.")

            if period[3] == "closed":
                cur.execute(
                    """SELECT report_sha256,reconciliation_passed
                       FROM sana_fiscal_period_close_snapshot
                       WHERE fiscal_period_id=%s""",
                    (str(fiscal_period_id),),
                )
                prior = cur.fetchone()
                if prior is None:
                    raise FiscalPeriodCloseError(
                        "Period is marked closed but immutable close evidence is missing; manual review is required."
                    )
                if owns_connection:
                    conn.commit()
                return FiscalPeriodCloseResult(
                    ledger_id, fiscal_period_id, True, True, bool(prior[1]), str(prior[0]), None
                )
            if period[3] != "open":
                raise FiscalPeriodCloseError("Only an open fiscal period can be closed.")

            cur.execute("SELECT status FROM sana_ledger WHERE id=%s FOR UPDATE", (str(ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[0] != "open":
                raise FiscalPeriodCloseError("Ledger is missing or not open.")

            cur.execute(
                """SELECT COUNT(*) FROM sana_journal
                   WHERE ledger_id=%s AND fiscal_period_id=%s AND status='draft'""",
                (str(ledger_id), str(fiscal_period_id)),
            )
            draft_count = int(cur.fetchone()[0])
            if draft_count:
                raise FiscalPeriodCloseError(
                    f"Cannot close period: {draft_count} draft journal(s) must be posted or cancelled."
                )

            report = self._reconciliation.reconcile(
                ledger_id=ledger_id, fiscal_period_id=fiscal_period_id,
                as_of_date=period[2], connection=conn,
            )
            if not report.passed:
                diagnostics = {
                    "missing_mappings": list(report.missing_mappings),
                    "missing_base_snapshots": report.missing_base_snapshots,
                    "later_activity_blockers": list(report.later_activity_blockers),
                    "currency_differences": [
                        {"direction": x.direction, "currency": x.currency,
                         "difference_minor": x.difference_minor}
                        for x in report.currency_checks if x.difference_minor
                    ],
                    "base_differences": [
                        {"direction": x.direction, "currency": x.base_currency,
                         "difference_minor": x.difference_minor}
                        for x in report.base_checks if x.difference_minor
                    ],
                }
                raise FiscalPeriodCloseError(
                    "Fiscal-period close blocked by reconciliation: " +
                    json.dumps(diagnostics, ensure_ascii=False, sort_keys=True)
                )

            payload = json.dumps(asdict(report), default=_json_default,
                                 ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            cur.execute(
                """INSERT INTO sana_fiscal_period_close_snapshot
                   (ledger_id,fiscal_period_id,closed_by,reconciliation_passed,
                    reconciliation_report,report_sha256,draft_journal_count)
                   VALUES (%s,%s,%s,true,%s::jsonb,%s,0)""",
                (str(ledger_id), str(fiscal_period_id),
                 str(closed_by) if closed_by else None, payload, digest),
            )
            cur.execute(
                """UPDATE sana_fiscal_period SET status='closed'
                   WHERE id=%s AND ledger_id=%s AND status='open'""",
                (str(fiscal_period_id), str(ledger_id)),
            )
            if cur.rowcount != 1:
                raise FiscalPeriodCloseError("Fiscal period status changed during close.")
            if owns_connection:
                conn.commit()
            return FiscalPeriodCloseResult(
                ledger_id, fiscal_period_id, True, False, True, digest, report
            )
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
