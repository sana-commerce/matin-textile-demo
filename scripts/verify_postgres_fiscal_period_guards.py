from __future__ import annotations

import uuid
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select, text

from sana_core.db import session_scope
from sana_core.fiscal_periods import (
    FiscalPeriodError, close_fiscal_period, decide_period_reopen,
    request_period_reopen, soft_close_fiscal_period,
)
from sana_core.models import (
    FiscalCalendar, FiscalPeriod, JournalEntry, JournalLine, LedgerAccount,
    Membership, Organization, OrganizationCurrency, OrganizationFinancialSettings,
    Permission, PeriodCloseRun, PeriodReopenEvent, Role, RolePermission, User,
)


def expect_database_rejection(label, operation, expected_text):
    try:
        operation()
    except Exception as exc:
        if expected_text not in str(exc):
            raise AssertionError(f"{label} failed for an unexpected reason: {exc}") from exc
    else:
        raise AssertionError(f"{label} was not rejected by PostgreSQL.")


def main():
    suffix = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    today = now.date()
    period_start = today.replace(day=1)
    period_end = today.replace(day=monthrange(today.year, today.month)[1])
    period_code = f"{today.year:04d}-{today.month:02d}"
    org_id = calendar_id = period_id = None
    with session_scope() as db:
        organization = Organization(
            code=f"FISCAL-PG-{suffix}", legal_name="Fiscal PostgreSQL Test",
            display_name="Fiscal PostgreSQL Test", default_locale="en-US",
        )
        requester = User(username=f"period-request-{suffix}", password_hash="test-hash")
        approver = User(username=f"period-approve-{suffix}", password_hash="test-hash")
        db.add_all([organization, requester, approver])
        db.flush()
        # Base currency must be explicitly enabled and configured before any
        # posted journal entry; period-close validation now enforces this.
        db.add(OrganizationCurrency(
            organization_id=organization.id, currency_code="IRR", is_enabled=True,
        ))
        db.add(OrganizationFinancialSettings(
            organization_id=organization.id, base_currency_code="IRR",
            rounding_mode="ROUND_HALF_UP",
        ))
        db.flush()
        manager_role = db.scalar(select(Role).where(Role.code == "organization_manager"))
        owner_role = db.scalar(select(Role).where(Role.code == "organization_owner"))
        if manager_role is None:
            raise AssertionError("System organization-manager role must be seeded by migration.")
        if owner_role is None:
            owner_role = Role(code="organization_owner", title="Test organization owner", is_system=True)
            db.add(owner_role)
            db.flush()
        fiscal_codes = [
            "fiscal_period.view", "fiscal_period.create", "fiscal_period.soft_close",
            "fiscal_period.close.request", "fiscal_period.close.approve",
            "fiscal_period.reopen.request", "fiscal_period.reopen.approve",
            "fiscal_period.snapshot.view",
        ]
        fiscal_permissions = list(db.scalars(select(Permission).where(Permission.code.in_(fiscal_codes))))
        existing_permission_ids = set(db.scalars(select(RolePermission.permission_id).where(
            RolePermission.role_id == owner_role.id
        )))
        db.add_all([
            RolePermission(role_id=owner_role.id, permission_id=permission.id)
            for permission in fiscal_permissions if permission.id not in existing_permission_ids
        ])
        db.flush()
        db.add_all([
            Membership(user_id=requester.id, organization_id=organization.id,
                       role_id=manager_role.id, is_active=True),
            Membership(user_id=approver.id, organization_id=organization.id,
                       role_id=owner_role.id, is_active=True),
        ])
        db.flush()
        bank_account = LedgerAccount(
            organization_id=organization.id, code="FISCAL-BANK",
            title="Fiscal test bank", account_type="asset", currency="IRR", is_active=True,
        )
        db.add(bank_account)
        db.flush()
        bank_account_id = bank_account.id
        calendar = FiscalCalendar(
            organization_id=organization.id, code="DEFAULT",
            name="Fiscal PostgreSQL Test", calendar_type="gregorian",
            timezone_name="UTC", is_default=True, is_active=True,
        )
        db.add(calendar)
        db.flush()
        period = FiscalPeriod(
            organization_id=organization.id, calendar_id=calendar.id,
            period_code=period_code, name=period_code, title=period_code,
            start_date=period_start, end_date=period_end,
            period_type="monthly", status="open", version=1, close_version=0,
        )
        db.add(period)
        db.flush()
        org_id, calendar_id, period_id = organization.id, calendar.id, period.id
        requester_id, approver_id = requester.id, approver.id

    # Overlapping periods in one calendar are prohibited under a transaction lock.
    def insert_overlap():
        with session_scope() as db:
            db.add(FiscalPeriod(
                organization_id=org_id, calendar_id=calendar_id,
                period_code=f"OVERLAP-{suffix}", name="Overlap", title="Overlap",
                start_date=today, end_date=period_end,
                period_type="monthly", status="open", version=1, close_version=0,
            ))
    expect_database_rejection("Overlapping fiscal period", insert_overlap, "Fiscal periods may not overlap")

    # Raw SQL bypasses the ORM event; the database trigger must assign the period.
    posted_id = str(uuid.uuid4())
    with session_scope() as db:
        db.execute(text("""
            INSERT INTO journal_entries
            (id, organization_id, branch_id, entry_no, entry_date, fiscal_period_id,
             description, status, source_type, source_id, posted_at, created_by)
            VALUES (:id, :org, NULL, :entry_no, :entry_date, NULL,
                    'Database-trigger period assignment', 'posted', 'test', :source_id,
                    :posted_at, NULL)
        """), {
            "id": posted_id, "org": org_id, "entry_no": f"FISCAL-AUTO-{suffix}",
            "entry_date": now, "source_id": suffix, "posted_at": now,
        })
        posted_line = JournalLine(
            journal_entry_id=posted_id, account_id=bank_account_id,
            description="Line inserted in original posting transaction",
            debit_minor=100, credit_minor=0, currency="IRR",
        )
        db.add(posted_line)
        db.flush()
        posted_line_id = posted_line.id
    with session_scope() as db:
        assigned = db.get(JournalEntry, posted_id)
        if assigned is None or assigned.fiscal_period_id != period_id:
            raise AssertionError("Database trigger did not assign the matching fiscal period.")

    # Posted journal headers and lines cannot be edited or deleted.
    def mutate_posted_header():
        with session_scope() as db:
            db.execute(text("UPDATE journal_entries SET description='tampered' WHERE id=:id"), {"id": posted_id})
    expect_database_rejection("Posted journal header mutation", mutate_posted_header, "Posted journal entries are immutable")

    def delete_posted_header():
        with session_scope() as db:
            db.execute(text("DELETE FROM journal_entries WHERE id=:id"), {"id": posted_id})
    expect_database_rejection("Posted journal deletion", delete_posted_header, "Posted journal entries cannot be deleted")

    def insert_late_posted_line():
        with session_scope() as db:
            db.add(JournalLine(
                journal_entry_id=posted_id, account_id=bank_account_id,
                description="Late line insertion", debit_minor=1,
                credit_minor=0, currency="IRR",
            ))
    expect_database_rejection(
        "Late posted journal-line insertion", insert_late_posted_line,
        "original posting transaction",
    )

    # A period cannot be closed without a completed, independently approved close run.
    def close_without_run():
        with session_scope() as db:
            db.execute(text("""
                UPDATE fiscal_periods SET status='closed', close_version=1 WHERE id=:id
            """), {"id": period_id})
    expect_database_rejection("Close without close run", close_without_run, "completed independently approved close run")

    # Create a structurally valid close run; only then may the period close.
    close_run_id = str(uuid.uuid4())
    with session_scope() as db:
        db.add(PeriodCloseRun(
            id=close_run_id, organization_id=org_id, fiscal_period_id=period_id,
            close_version=1, status="completed",
            checks_json={"balanced": True}, trial_balance_json={"debit": 0, "credit": 0},
            snapshot_sha256="a" * 64, requested_by=requester_id, approved_by=approver_id,
            started_at=now, completed_at=now,
        ))
    with session_scope() as db:
        db.execute(text("""
            UPDATE fiscal_periods
            SET status='closed', close_version=1, closed_at=:now, closed_by=:actor
            WHERE id=:id
        """), {"id": period_id, "now": now, "actor": approver_id})

    # A direct posted insert and a draft-to-post transition are blocked while closed.
    def post_into_closed_period():
        with session_scope() as db:
            db.execute(text("""
                INSERT INTO journal_entries
                (id, organization_id, branch_id, entry_no, entry_date, fiscal_period_id,
                 description, status, source_type, source_id, posted_at, created_by)
                VALUES (:id, :org, NULL, :entry_no, :entry_date, NULL,
                        'Closed period posting', 'posted', 'test', :source_id, :posted_at, NULL)
            """), {
                "id": str(uuid.uuid4()), "org": org_id, "entry_no": f"FISCAL-CLOSED-{suffix}",
                "entry_date": now, "source_id": suffix, "posted_at": now,
            })
    expect_database_rejection("Posting into closed fiscal period", post_into_closed_period, "Fiscal period is not open for posting")

    draft_id = str(uuid.uuid4())
    with session_scope() as db:
        db.execute(text("""
            INSERT INTO journal_entries
            (id, organization_id, branch_id, entry_no, entry_date, fiscal_period_id,
             description, status, source_type, source_id, posted_at, created_by)
            VALUES (:id, :org, NULL, :entry_no, :entry_date, :period,
                    'Draft in closed period', 'draft', 'test', :source_id, NULL, NULL)
        """), {
            "id": draft_id, "org": org_id, "entry_no": f"FISCAL-DRAFT-{suffix}",
            "entry_date": now, "period": period_id, "source_id": suffix,
        })
    def promote_closed_draft():
        with session_scope() as db:
            db.execute(text("UPDATE journal_entries SET status='posted', posted_at=:now WHERE id=:id"),
                       {"now": now, "id": draft_id})
    expect_database_rejection("Promoting draft in closed period", promote_closed_draft, "Fiscal period is not open for posting")

    def mutate_posted_line():
        with session_scope() as db:
            db.execute(text("UPDATE journal_lines SET description='tampered' WHERE id=:id"),
                       {"id": posted_line_id})
    expect_database_rejection("Posted journal-line mutation", mutate_posted_line, "Posted journal lines are immutable")

    def delete_posted_line():
        with session_scope() as db:
            db.execute(text("DELETE FROM journal_lines WHERE id=:id"), {"id": posted_line_id})
    expect_database_rejection("Posted journal-line deletion", delete_posted_line, "Posted journal lines are immutable")

    # Reopen requires a pending event and a different approver, then posting is permitted again.
    reopen_id = str(uuid.uuid4())
    with session_scope() as db:
        db.add(PeriodReopenEvent(
            id=reopen_id, organization_id=org_id, fiscal_period_id=period_id,
            close_run_id=close_run_id, request_reason="Correct a documented historical posting",
            status="pending", requested_by=requester_id, requested_at=now,
        ))
    with session_scope() as db:
        db.execute(text("""
            UPDATE period_reopen_events
            SET status='approved', decided_by=:actor, decided_at=:now
            WHERE id=:id
        """), {"actor": approver_id, "now": now, "id": reopen_id})
        db.execute(text("""
            UPDATE fiscal_periods SET status='reopened' WHERE id=:id
        """), {"id": period_id})

    reopened_post_id = str(uuid.uuid4())
    with session_scope() as db:
        db.execute(text("""
            INSERT INTO journal_entries
            (id, organization_id, branch_id, entry_no, entry_date, fiscal_period_id,
             description, status, source_type, source_id, posted_at, created_by)
            VALUES (:id, :org, NULL, :entry_no, :entry_date, NULL,
                    'Posting after approved reopen', 'posted', 'test', :source_id, :posted_at, NULL)
        """), {
            "id": reopened_post_id, "org": org_id, "entry_no": f"FISCAL-REOPEN-{suffix}",
            "entry_date": now, "source_id": suffix, "posted_at": now,
        })
    with session_scope() as db:
        reopened = db.get(JournalEntry, reopened_post_id)
        if reopened is None or reopened.fiscal_period_id != period_id:
            raise AssertionError("Posting after approved period reopen was not assigned correctly.")

    # Close-run and reopen-event audit records are immutable after their one permitted transition.
    def mutate_close_run():
        with session_scope() as db:
            db.execute(text("UPDATE period_close_runs SET status='failed' WHERE id=:id"), {"id": close_run_id})
    expect_database_rejection("Period close-run mutation", mutate_close_run, "Period close runs are immutable")

    def mutate_reopen_event():
        with session_scope() as db:
            db.execute(text("UPDATE period_reopen_events SET request_reason='tampered' WHERE id=:id"),
                       {"id": reopen_id})
    expect_database_rejection("Period reopen-event mutation", mutate_reopen_event, "append-only")


    # Exercise the application services and role permissions on a separate empty period.
    service_start = period_end + timedelta(days=1)
    service_start = service_start.replace(day=1)
    service_end = date(
        service_start.year, service_start.month,
        monthrange(service_start.year, service_start.month)[1],
    )
    service_period_id = str(uuid.uuid4())
    with session_scope() as db:
        db.add(FiscalPeriod(
            id=service_period_id, organization_id=org_id, calendar_id=calendar_id,
            period_code=f"SVC-{service_start.year}-{service_start.month:02d}",
            name="Service close test", title="Service close test",
            start_date=service_start, end_date=service_end,
            period_type="monthly", status="open", version=1, close_version=0,
        ))
    soft_close_fiscal_period(
        service_period_id, actor_user_id=requester_id,
        reason="Prepare independent close service test",
    )
    blocking_draft_id = str(uuid.uuid4())
    with session_scope() as db:
        db.add(JournalEntry(
            id=blocking_draft_id, organization_id=org_id,
            entry_no=f"FISCAL-BLOCK-CLOSE-{suffix}",
            entry_date=datetime(service_start.year, service_start.month, 2, 12, tzinfo=timezone.utc),
            description="Draft must block period close", status="draft",
        ))
    try:
        close_fiscal_period(
            service_period_id, requested_by=requester_id, approved_by=approver_id,
        )
    except FiscalPeriodError as exc:
        if "draft_journal_entries" not in str(exc):
            raise AssertionError(f"Close was blocked for an unexpected reason: {exc}") from exc
    else:
        raise AssertionError("A draft journal entry did not block fiscal period close.")
    with session_scope() as db:
        blocking_draft = db.get(JournalEntry, blocking_draft_id)
        db.delete(blocking_draft)
    service_close_run_id = close_fiscal_period(
        service_period_id, requested_by=requester_id, approved_by=approver_id,
    )
    service_reopen_id = request_period_reopen(
        service_period_id, requested_by=requester_id,
        reason="Verify controlled application reopen workflow",
    )
    decide_period_reopen(
        service_reopen_id, decided_by=approver_id, approve=True,
        decision_reason="Integration test approval",
    )
    with session_scope() as db:
        service_period = db.get(FiscalPeriod, service_period_id)
        service_run = db.get(PeriodCloseRun, service_close_run_id)
        service_reopen = db.get(PeriodReopenEvent, service_reopen_id)
        if service_period.status != "reopened" or service_run.status != "completed":
            raise AssertionError("Fiscal period close service did not produce a completed close and reopen.")
        if service_run.requested_by == service_run.approved_by or service_run.snapshot_sha256 is None:
            raise AssertionError("Fiscal close service did not preserve independent approval and snapshot hash.")
        if service_reopen.status != "approved" or service_reopen.decided_by != approver_id:
            raise AssertionError("Fiscal period reopen service did not record its independent approval.")

    print("PostgreSQL fiscal-period assignment, close, reopen and posting guards: passed")


if __name__ == "__main__":
    main()
