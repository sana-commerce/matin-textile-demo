"""Two-person approval workflow for fiscal-period closing."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
import hashlib
import json
from typing import Callable, Optional
from uuid import UUID, uuid4

from .fx_reconciliation import FXControlReconciliationService
from .period_close import FiscalPeriodCloseService, _json_default


class FiscalPeriodCloseApprovalError(ValueError):
    """A close request cannot be submitted or decided safely."""


@dataclass(frozen=True)
class FiscalPeriodCloseRequestResult:
    request_id: UUID
    ledger_id: UUID
    fiscal_period_id: UUID
    status: str
    report_sha256: str
    already_requested: bool


@dataclass(frozen=True)
class FiscalPeriodCloseDecisionResult:
    request_id: UUID
    status: str
    decided_by: Optional[UUID]
    close_snapshot_sha256: Optional[str]


class FiscalPeriodCloseApprovalService:
    """Request, approve or reject period close with separation of duties."""

    def __init__(self, connection_factory: Callable[[], object],
                 reconciliation: Optional[FXControlReconciliationService] = None,
                 close_service: Optional[FiscalPeriodCloseService] = None):
        self._connection_factory = connection_factory
        self._reconciliation = reconciliation or FXControlReconciliationService(connection_factory)
        self._close = close_service or FiscalPeriodCloseService(connection_factory, self._reconciliation)

    def request(self, *, ledger_id: UUID, fiscal_period_id: UUID,
                request_reason: str, idempotency_key: str,
                requested_by: Optional[UUID] = None, connection=None
                ) -> FiscalPeriodCloseRequestResult:
        if requested_by is None:
            raise FiscalPeriodCloseApprovalError("An authenticated requester is required.")
        if not request_reason or not request_reason.strip():
            raise FiscalPeriodCloseApprovalError("A reason for requesting period close is required.")
        if not idempotency_key or len(idempotency_key) > 120:
            raise FiscalPeriodCloseApprovalError("A stable idempotency key is required.")
        owns = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute(
                """SELECT ledger_id,starts_on,ends_on,status FROM sana_fiscal_period
                   WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                (str(fiscal_period_id),str(ledger_id)),
            )
            period=cur.fetchone()
            if period is None or period[3] != "open":
                raise FiscalPeriodCloseApprovalError("An open fiscal period belonging to this ledger is required.")
            cur.execute(
                "SELECT status FROM sana_ledger WHERE id=%s FOR UPDATE",(str(ledger_id),)
            )
            ledger=cur.fetchone()
            if ledger is None or ledger[0] != "open":
                raise FiscalPeriodCloseApprovalError("An open ledger is required.")
            cur.execute(
                """SELECT id,fiscal_period_id,request_reason,report_sha256,status
                   FROM sana_fiscal_period_close_request
                   WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                (str(ledger_id),idempotency_key),
            )
            prior=cur.fetchone()
            if prior:
                if (str(prior[1])!=str(fiscal_period_id)
                    or str(prior[2])!=request_reason.strip()):
                    raise FiscalPeriodCloseApprovalError("Idempotency key was used for a different close request.")
                if owns: conn.commit()
                return FiscalPeriodCloseRequestResult(
                    UUID(str(prior[0])),ledger_id,fiscal_period_id,str(prior[4]),
                    str(prior[3]),True,
                )
            cur.execute(
                """SELECT COUNT(*) FROM sana_journal
                   WHERE ledger_id=%s AND fiscal_period_id=%s AND status='draft'""",
                (str(ledger_id),str(fiscal_period_id)),
            )
            drafts=int(cur.fetchone()[0])
            if drafts:
                raise FiscalPeriodCloseApprovalError(
                    f"Close request blocked: {drafts} draft journal(s) remain."
                )
            report=self._reconciliation.reconcile(
                ledger_id=ledger_id,fiscal_period_id=fiscal_period_id,
                as_of_date=period[2],connection=conn,
            )
            if not report.passed:
                from .fx_reconciliation import build_fx_discrepancy_report
                diagnostics=asdict(build_fx_discrepancy_report(report))
                raise FiscalPeriodCloseApprovalError(
                    "Close request blocked by reconciliation: "+
                    json.dumps(diagnostics,default=_json_default,ensure_ascii=False,sort_keys=True)
                )
            payload=json.dumps(asdict(report),default=_json_default,
                               ensure_ascii=False,sort_keys=True,separators=(",",":"))
            digest=hashlib.sha256(payload.encode("utf-8")).hexdigest()
            request_id=uuid4()
            cur.execute(
                """INSERT INTO sana_fiscal_period_close_request
                   (id,ledger_id,fiscal_period_id,requested_by,request_reason,
                    reconciliation_report,report_sha256,idempotency_key)
                   VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s)""",
                (str(request_id),str(ledger_id),str(fiscal_period_id),
                 str(requested_by) if requested_by else None,request_reason.strip(),
                 payload,digest,idempotency_key),
            )
            cur.execute(
                """INSERT INTO sana_fiscal_period_close_event
                   (id,request_id,event_type,actor_user_id,reason,metadata)
                   VALUES (%s,%s,'requested',%s,%s,%s::jsonb)""",
                (str(uuid4()),str(request_id),str(requested_by) if requested_by else None,
                 request_reason.strip(),json.dumps({"report_sha256":digest})),
            )
            if owns: conn.commit()
            return FiscalPeriodCloseRequestResult(
                request_id,ledger_id,fiscal_period_id,"pending",digest,False
            )
        except Exception:
            if owns: conn.rollback()
            raise
        finally:
            if owns: conn.close()

    def approve(self, *, request_id: UUID, approver_id: UUID,
                decision_reason: str = "Approved", connection=None
                ) -> FiscalPeriodCloseDecisionResult:
        if approver_id is None:
            raise FiscalPeriodCloseApprovalError("An authenticated approver is required.")
        owns=connection is None
        conn=connection if connection is not None else self._connection_factory()
        try:
            cur=conn.cursor()
            # Read identifiers without a row lock, then lock period before request.
            # This matches the period-first lock order used by posting/request creation.
            cur.execute(
                """SELECT ledger_id,fiscal_period_id,requested_by,status
                   FROM sana_fiscal_period_close_request WHERE id=%s""",
                (str(request_id),),
            )
            req=cur.fetchone()
            if req is None: raise FiscalPeriodCloseApprovalError("Close request was not found.")
            ledger_id,period_id,requester,status=req
            if status=="approved":
                cur.execute(
                    """SELECT s.report_sha256,r.decided_by FROM sana_fiscal_period_close_request r
                       JOIN sana_fiscal_period_close_snapshot s ON s.id=r.close_snapshot_id
                       WHERE r.id=%s""",(str(request_id),)
                )
                row=cur.fetchone()
                if owns: conn.commit()
                return FiscalPeriodCloseDecisionResult(
                    request_id,"approved",UUID(str(row[1])) if row and row[1] else None,
                    str(row[0]) if row else None,
                )
            if status!="pending":
                raise FiscalPeriodCloseApprovalError("Only pending close requests can be approved.")
            if not decision_reason or not decision_reason.strip():
                raise FiscalPeriodCloseApprovalError("An approval reason is required.")
            cur.execute(
                """SELECT status FROM sana_fiscal_period
                   WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                (str(period_id),str(ledger_id)),
            )
            period_state=cur.fetchone()
            if period_state is None or period_state[0] != "open":
                raise FiscalPeriodCloseApprovalError(
                    "The requested fiscal period is no longer open; this request cannot approve a prior close."
                )
            cur.execute(
                """SELECT ledger_id,fiscal_period_id,requested_by,status
                   FROM sana_fiscal_period_close_request WHERE id=%s FOR UPDATE""",
                (str(request_id),),
            )
            req=cur.fetchone()
            if req is None:
                raise FiscalPeriodCloseApprovalError("Close request was not found.")
            ledger_id,period_id,requester,status=req
            if status=="approved":
                cur.execute(
                    """SELECT s.report_sha256,r.decided_by FROM sana_fiscal_period_close_request r
                       JOIN sana_fiscal_period_close_snapshot s ON s.id=r.close_snapshot_id
                       WHERE r.id=%s""",(str(request_id),)
                )
                row=cur.fetchone()
                if owns: conn.commit()
                return FiscalPeriodCloseDecisionResult(
                    request_id,"approved",UUID(str(row[1])) if row and row[1] else None,
                    str(row[0]) if row else None,
                )
            if status!="pending":
                raise FiscalPeriodCloseApprovalError("Only pending close requests can be approved.")
            if requester is not None and str(requester)==str(approver_id):
                raise FiscalPeriodCloseApprovalError("Requester and approver must be different users.")
            if not decision_reason or not decision_reason.strip():
                raise FiscalPeriodCloseApprovalError("An approval reason is required.")
            cur.execute(
                """SELECT status FROM sana_fiscal_period
                   WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                (str(period_id),str(ledger_id)),
            )
            period_state=cur.fetchone()
            if period_state is None or period_state[0] != "open":
                raise FiscalPeriodCloseApprovalError(
                    "The requested fiscal period is no longer open; this request cannot approve a prior close."
                )
            closed=self._close.close(
                ledger_id=UUID(str(ledger_id)),fiscal_period_id=UUID(str(period_id)),
                closed_by=approver_id,connection=conn,
            )
            cur.execute(
                """SELECT id FROM sana_fiscal_period_close_snapshot
                   WHERE fiscal_period_id=%s""",(str(period_id),)
            )
            snapshot=cur.fetchone()
            if snapshot is None: raise FiscalPeriodCloseApprovalError("Close evidence was not created.")
            cur.execute(
                """UPDATE sana_fiscal_period_close_request
                   SET status='approved',decided_by=%s,decided_at=now(),
                       decision_reason=%s,close_snapshot_id=%s WHERE id=%s AND status='pending'""",
                (str(approver_id),decision_reason.strip(),str(snapshot[0]),str(request_id)),
            )
            if cur.rowcount!=1: raise FiscalPeriodCloseApprovalError("Close request decision raced with another action.")
            cur.execute(
                """INSERT INTO sana_fiscal_period_close_event
                   (id,request_id,event_type,actor_user_id,reason,metadata)
                   VALUES (%s,%s,'approved',%s,%s,%s::jsonb)""",
                (str(uuid4()),str(request_id),str(approver_id),decision_reason.strip(),
                 json.dumps({"close_snapshot_sha256":closed.snapshot_sha256})),
            )
            if owns: conn.commit()
            return FiscalPeriodCloseDecisionResult(request_id,"approved",approver_id,closed.snapshot_sha256)
        except Exception:
            if owns: conn.rollback()
            raise
        finally:
            if owns: conn.close()

    def reject(self, *, request_id: UUID, reviewer_id: UUID,
               reason: str, connection=None) -> FiscalPeriodCloseDecisionResult:
        if reviewer_id is None or not reason or not reason.strip():
            raise FiscalPeriodCloseApprovalError("An authenticated reviewer and rejection reason are required.")
        owns=connection is None
        conn=connection if connection is not None else self._connection_factory()
        try:
            cur=conn.cursor()
            cur.execute(
                """SELECT ledger_id,fiscal_period_id,requested_by,status
                   FROM sana_fiscal_period_close_request WHERE id=%s FOR UPDATE""",
                (str(request_id),),
            )
            req=cur.fetchone()
            if req is None: raise FiscalPeriodCloseApprovalError("Close request was not found.")
            if req[3]!="pending": raise FiscalPeriodCloseApprovalError("Only pending close requests can be rejected.")
            if req[2] is not None and str(req[2])==str(reviewer_id):
                raise FiscalPeriodCloseApprovalError("Requester cannot decide their own close request.")
            cur.execute(
                """UPDATE sana_fiscal_period_close_request
                   SET status='rejected',decided_by=%s,decided_at=now(),decision_reason=%s
                   WHERE id=%s AND status='pending'""",
                (str(reviewer_id),reason.strip(),str(request_id)),
            )
            if cur.rowcount!=1: raise FiscalPeriodCloseApprovalError("Close request decision raced with another action.")
            cur.execute(
                """INSERT INTO sana_fiscal_period_close_event
                   (id,request_id,event_type,actor_user_id,reason)
                   VALUES (%s,%s,'rejected',%s,%s)""",
                (str(uuid4()),str(request_id),str(reviewer_id),reason.strip()),
            )
            if owns: conn.commit()
            return FiscalPeriodCloseDecisionResult(request_id,"rejected",reviewer_id,None)
        except Exception:
            if owns: conn.rollback()
            raise
        finally:
            if owns: conn.close()
