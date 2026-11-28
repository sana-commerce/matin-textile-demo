"""Initial shared identity, organization, session and audit data model."""
from __future__ import annotations
import uuid
from sqlalchemy import BigInteger, LargeBinary
from datetime import date, datetime, timezone
from decimal import Decimal
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

def new_id() -> str:
    return str(uuid.uuid4())

def utcnow() -> datetime:
    return datetime.now(timezone.utc)

class Base(DeclarativeBase):
    pass

class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

class Person(Base, TimestampMixin):
    __tablename__ = "people"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_type: Mapped[str] = mapped_column(String(20), nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    national_or_registration_id: Mapped[str | None] = mapped_column(String(80), unique=True)
    phone: Mapped[str | None] = mapped_column(String(40), index=True)
    email: Mapped[str | None] = mapped_column(String(254), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

class Organization(Base, TimestampMixin):
    __tablename__ = "organizations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    legal_name: Mapped[str] = mapped_column(String(240), nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    default_locale: Mapped[str] = mapped_column(String(12), default="fa-IR", nullable=False)
    base_currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    branches: Mapped[list["Branch"]] = relationship(back_populates="organization", cascade="all, delete-orphan")

class Branch(Base, TimestampMixin):
    __tablename__ = "branches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    branch_type: Mapped[str] = mapped_column(String(40), default="general", nullable=False)
    address: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    organization: Mapped[Organization] = relationship(back_populates="branches")
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_branch_org_code"),)

class User(Base, TimestampMixin):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str | None] = mapped_column(ForeignKey("people.id", ondelete="SET NULL"), unique=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(300), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    memberships: Mapped[list["Membership"]] = relationship(back_populates="user", cascade="all, delete-orphan")

class Role(Base):
    __tablename__ = "roles"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

class Permission(Base):
    __tablename__ = "permissions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(180), nullable=False)

class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    permission_id: Mapped[str] = mapped_column(ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True)

class Membership(Base, TimestampMixin):
    __tablename__ = "memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="SET NULL"))
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    display_name_override: Mapped[str | None] = mapped_column(String(240))
    phone_override: Mapped[str | None] = mapped_column(String(40))
    email_override: Mapped[str | None] = mapped_column(String(254))
    user: Mapped[User] = relationship(back_populates="memberships")
    __table_args__ = (UniqueConstraint("user_id", "organization_id", "branch_id", "role_id", name="uq_membership_scope_role"),)

class UserSession(Base):
    __tablename__ = "user_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(500))
    active_organization_id: Mapped[str | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL")
    )
    active_branch_id: Mapped[str | None] = mapped_column(
        ForeignKey("branches.id", ondelete="SET NULL")
    )
    __table_args__ = (Index("ix_session_user_expiry", "user_id", "expires_at"),)

class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    identity_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ip_address: Mapped[str] = mapped_column(String(64), nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    __table_args__ = (
        Index("ix_login_attempt_identity_time", "identity_hash", "ip_address", "attempted_at"),
        Index("ix_login_attempt_ip_time", "ip_address", "attempted_at"),
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str | None] = mapped_column(ForeignKey("organizations.id", ondelete="SET NULL"), index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="SET NULL"), index=True)
    actor_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    actor_type: Mapped[str] = mapped_column(String(24), default="system", nullable=False, index=True)
    actor_label: Mapped[str | None] = mapped_column(String(180))
    event_code: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(60), default="general", nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), default="info", nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), default="success", nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(40), default="application", nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(100))
    entity_id: Mapped[str | None] = mapped_column(String(100))
    correlation_id: Mapped[str | None] = mapped_column(String(80), index=True)
    request_id: Mapped[str | None] = mapped_column(String(80), index=True)
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(500))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class LedgerAccount(Base):
    __tablename__ = "ledger_accounts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    account_type: Mapped[str] = mapped_column(String(24), nullable=False)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_ledger_account_org_code"),)

class FiscalCalendar(Base, TimestampMixin):
    __tablename__ = "fiscal_calendars"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    calendar_type: Mapped[str] = mapped_column(String(20), default="gregorian", nullable=False)
    timezone_name: Mapped[str] = mapped_column(String(80), default="UTC", nullable=False)
    year_start_month: Mapped[int] = mapped_column(default=1, nullable=False)
    year_start_day: Mapped[int] = mapped_column(default=1, nullable=False)
    is_default: Mapped[bool] = mapped_column(default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_fiscal_calendar_org_code"),
        CheckConstraint("calendar_type IN ('gregorian', 'jalali', 'custom')", name="ck_fiscal_calendar_type"),
        CheckConstraint("year_start_month BETWEEN 1 AND 12", name="ck_fiscal_calendar_start_month"),
        CheckConstraint("year_start_day BETWEEN 1 AND 31", name="ck_fiscal_calendar_start_day"),
    )


class FiscalPeriod(Base, TimestampMixin):
    __tablename__ = "fiscal_periods"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    calendar_id: Mapped[str] = mapped_column(ForeignKey("fiscal_calendars.id", ondelete="RESTRICT"), nullable=False, index=True)
    period_code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_type: Mapped[str] = mapped_column(String(20), default="annual", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    version: Mapped[int] = mapped_column(default=1, nullable=False)
    close_version: Mapped[int] = mapped_column(default=0, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    __table_args__ = (
        UniqueConstraint("calendar_id", "period_code", name="uq_fiscal_period_calendar_code"),
        CheckConstraint("start_date <= end_date", name="ck_fiscal_period_date_range"),
        CheckConstraint("period_type IN ('monthly', 'quarterly', 'annual', 'opening', 'adjustment')", name="ck_fiscal_period_type"),
        CheckConstraint("status IN ('open', 'soft_close', 'closing', 'closed', 'reopened')", name="ck_fiscal_period_status"),
        CheckConstraint("version > 0", name="ck_fiscal_period_positive_version"),
        CheckConstraint("close_version >= 0", name="ck_fiscal_period_close_version"),
    )


class PeriodCloseRun(Base):
    __tablename__ = "period_close_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    fiscal_period_id: Mapped[str] = mapped_column(ForeignKey("fiscal_periods.id", ondelete="RESTRICT"), nullable=False, index=True)
    close_version: Mapped[int] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    checks_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    trial_balance_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    snapshot_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("fiscal_period_id", "close_version", name="uq_period_close_version"),
        CheckConstraint("close_version > 0", name="ck_period_close_positive_version"),
        CheckConstraint("status IN ('completed', 'failed')", name="ck_period_close_status"),
    )


class PeriodReopenEvent(Base):
    __tablename__ = "period_reopen_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    fiscal_period_id: Mapped[str] = mapped_column(ForeignKey("fiscal_periods.id", ondelete="RESTRICT"), nullable=False, index=True)
    close_run_id: Mapped[str | None] = mapped_column(ForeignKey("period_close_runs.id", ondelete="RESTRICT"))
    request_reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    requested_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_period_reopen_status"),
    )


class JournalEntry(Base):
    __tablename__ = "journal_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    fiscal_period_id: Mapped[str] = mapped_column(
        ForeignKey("fiscal_periods.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    posting_txid: Mapped[int | None] = mapped_column(BigInteger)
    entry_no: Mapped[str] = mapped_column(String(60), nullable=False)
    entry_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    source_type: Mapped[str | None] = mapped_column(String(80))
    source_id: Mapped[str | None] = mapped_column(String(80))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("organization_id", "entry_no", name="uq_journal_org_entry_no"),)

class JournalLine(Base):
    __tablename__ = "journal_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    journal_entry_id: Mapped[str] = mapped_column(ForeignKey("journal_entries.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False)
    description: Mapped[str | None] = mapped_column(String(300))
    debit_minor: Mapped[int] = mapped_column(default=0, nullable=False)
    credit_minor: Mapped[int] = mapped_column(default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)
    __table_args__ = (
        CheckConstraint("debit_minor >= 0", name="ck_journal_line_debit_nonnegative"),
        CheckConstraint("credit_minor >= 0", name="ck_journal_line_credit_nonnegative"),
        CheckConstraint(
            "NOT (debit_minor > 0 AND credit_minor > 0)",
            name="ck_journal_line_single_sided",
        ),
        CheckConstraint(
            "debit_minor > 0 OR credit_minor > 0",
            name="ck_journal_line_nonzero",
        ),
    )

class TreasuryCheck(Base, TimestampMixin):
    __tablename__ = "treasury_checks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    direction: Mapped[str] = mapped_column(String(12), nullable=False)  # received | issued
    check_number: Mapped[str] = mapped_column(String(80), nullable=False)
    bank_name: Mapped[str | None] = mapped_column(String(120))
    amount_minor: Mapped[int] = mapped_column(nullable=False)
    currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)
    received_from_person_id: Mapped[str | None] = mapped_column(ForeignKey("people.id", ondelete="SET NULL"))
    issued_to_person_id: Mapped[str | None] = mapped_column(ForeignKey("people.id", ondelete="SET NULL"))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="in_custody", nullable=False)
    allocation_status: Mapped[str] = mapped_column(String(24), default="unallocated", nullable=False)
    current_custodian: Mapped[str | None] = mapped_column(String(180))
    memo: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (Index("ix_treasury_check_org_status_due", "organization_id", "status", "due_date"),)

class TreasuryCheckEvent(Base):
    __tablename__ = "treasury_check_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    check_id: Mapped[str] = mapped_column(ForeignKey("treasury_checks.id", ondelete="RESTRICT"), nullable=False, index=True)
    event_code: Mapped[str] = mapped_column(String(40), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str | None] = mapped_column(String(24))
    from_allocation_status: Mapped[str | None] = mapped_column(String(24))
    to_allocation_status: Mapped[str | None] = mapped_column(String(24))
    from_custodian: Mapped[str | None] = mapped_column(String(180))
    to_custodian: Mapped[str | None] = mapped_column(String(180))
    amount_minor: Mapped[int | None] = mapped_column(BigInteger)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    accounting_journal_entry_id: Mapped[str | None] = mapped_column(
        ForeignKey("journal_entries.id", ondelete="RESTRICT")
    )


class TreasuryAccountingRule(Base):
    """Organization-scoped debit/credit mapping for a treasury event code."""
    __tablename__ = "treasury_accounting_rules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_code: Mapped[str] = mapped_column(String(60), nullable=False)
    debit_account_id: Mapped[str] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    credit_account_id: Mapped[str] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "event_code", name="uq_treasury_rule_org_event"),
    )


class BankStatement(Base, TimestampMixin):
    """Imported bank statement header used for controlled reconciliation."""
    __tablename__ = "bank_statements"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    ledger_account_id: Mapped[str] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    statement_reference: Mapped[str] = mapped_column(String(100), nullable=False)
    statement_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    opening_balance_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    closing_balance_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    imported_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reconciled_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "ledger_account_id", "statement_reference",
            name="uq_bank_statement_account_reference",
        ),
    )


class BankStatementLine(Base):
    """A signed bank transaction; positive values increase the bank balance."""
    __tablename__ = "bank_statement_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    statement_id: Mapped[str] = mapped_column(
        ForeignKey("bank_statements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_number: Mapped[int] = mapped_column(nullable=False)
    transaction_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    value_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    bank_reference: Mapped[str | None] = mapped_column(String(160))
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    matched_treasury_event_id: Mapped[str | None] = mapped_column(
        ForeignKey("treasury_check_events.id", ondelete="RESTRICT"), unique=True
    )
    match_status: Mapped[str] = mapped_column(String(20), default="unmatched", nullable=False)
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    matched_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("statement_id", "line_number", name="uq_bank_statement_line_number"),
    )




class BankStatementImport(Base, TimestampMixin):
    """Immutable uploaded bank statement file and its idempotency fingerprint."""
    __tablename__ = "bank_statement_imports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    ledger_account_id: Mapped[str] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    statement_id: Mapped[str] = mapped_column(
        ForeignKey("bank_statements.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_format: Mapped[str] = mapped_column(String(12), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    raw_content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    parser_version: Mapped[str] = mapped_column(String(32), nullable=False)
    row_count: Mapped[int] = mapped_column(nullable=False)
    import_status: Mapped[str] = mapped_column(String(20), default="imported", nullable=False)
    imported_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "ledger_account_id", "content_sha256",
            name="uq_bank_import_org_account_hash",
        ),
        CheckConstraint("content_size_bytes > 0", name="ck_bank_import_positive_size"),
        CheckConstraint("row_count > 0", name="ck_bank_import_positive_rows"),
        CheckConstraint("file_format IN ('csv', 'xlsx')", name="ck_bank_import_format"),
    )

class BankReconciliationSnapshot(Base):
    """Immutable, versioned result captured when a bank statement is finalized."""
    __tablename__ = "bank_reconciliation_snapshots"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    statement_id: Mapped[str] = mapped_column(
        ForeignKey("bank_statements.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    snapshot_version: Mapped[int] = mapped_column(nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    reconciliation_status: Mapped[str] = mapped_column(String(32), nullable=False)
    report_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    report_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    finalized_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    finalized_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        UniqueConstraint("statement_id", "snapshot_version", name="uq_bank_recon_snapshot_version"),
        CheckConstraint("snapshot_version > 0", name="ck_bank_recon_snapshot_positive_version"),
        CheckConstraint(
            "reconciliation_status IN ('balanced', 'balanced_with_exceptions')",
            name="ck_bank_recon_snapshot_status",
        ),
    )


class BankReconciliationAdjustment(Base, TimestampMixin):
    """Two-person approved bank adjustment with immutable posted and reversal journals."""
    __tablename__ = "bank_reconciliation_adjustments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    statement_id: Mapped[str] = mapped_column(
        ForeignKey("bank_statements.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    statement_line_id: Mapped[str] = mapped_column(
        ForeignKey("bank_statement_lines.id", ondelete="RESTRICT"), nullable=False
    )
    offset_account_id: Mapped[str] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    bank_effect: Mapped[str] = mapped_column(String(12), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    requested_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    journal_entry_id: Mapped[str | None] = mapped_column(
        ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True
    )
    reversal_journal_entry_id: Mapped[str | None] = mapped_column(
        ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True
    )
    reversed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("amount_minor > 0", name="ck_bank_adjustment_positive_amount"),
        CheckConstraint("bank_effect IN ('increase', 'decrease')", name="ck_bank_adjustment_effect"),
        CheckConstraint("status IN ('pending', 'posted', 'reversed', 'rejected')", name="ck_bank_adjustment_status"),
    )


class BankMatch(Base):
    """Positive-value allocation between a bank line and a posted treasury event."""
    __tablename__ = "bank_matches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    bank_statement_line_id: Mapped[str] = mapped_column(
        ForeignKey("bank_statement_lines.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    treasury_event_id: Mapped[str | None] = mapped_column(
        ForeignKey("treasury_check_events.id", ondelete="RESTRICT"), index=True
    )
    journal_line_id: Mapped[str | None] = mapped_column(
        ForeignKey("journal_lines.id", ondelete="RESTRICT"), index=True
    )
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    matched_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reversed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reversal_reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint("amount_minor > 0", name="ck_bank_match_positive_amount"),
        CheckConstraint("status IN ('active', 'reversed')", name="ck_bank_match_status"),
        CheckConstraint(
            "treasury_event_id IS NOT NULL OR journal_line_id IS NOT NULL",
            name="ck_bank_match_has_target",
        ),
    )


class TreasuryCheckAllocation(Base):
    __tablename__ = "treasury_check_allocations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    check_id: Mapped[str] = mapped_column(ForeignKey("treasury_checks.id", ondelete="RESTRICT"), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_id: Mapped[str] = mapped_column(String(80), nullable=False)
    amount_minor: Mapped[int] = mapped_column(nullable=False)
    allocated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    allocated_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)


class TreasuryCheckAllocationReversal(Base):
    """Append-only record of an allocation released after a bounced or returned check."""
    __tablename__ = "treasury_check_allocation_reversals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    allocation_id: Mapped[str] = mapped_column(ForeignKey("treasury_check_allocations.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reversed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    reversed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reason: Mapped[str] = mapped_column(String(300), nullable=False)


class TreasuryCheckTransfer(Base, TimestampMixin):
    """Single-beneficiary endorsement/hand-off of a received check."""
    __tablename__ = "treasury_check_transfers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    check_id: Mapped[str] = mapped_column(ForeignKey("treasury_checks.id", ondelete="RESTRICT"), nullable=False, unique=True)
    supplier_account_id: Mapped[str] = mapped_column(ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="delivered", nullable=False)
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bounced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supplier_payment_id: Mapped[str | None] = mapped_column(ForeignKey("supplier_payments.id", ondelete="RESTRICT"), unique=True)
    settlement_journal_entry_id: Mapped[str | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True)
    reversal_journal_entry_id: Mapped[str | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True)
    evidence_reference: Mapped[str | None] = mapped_column(String(240))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)


class TreasuryCheckTransferEvent(Base):
    """Append-only delivery, acknowledgment and bank-return history."""
    __tablename__ = "treasury_check_transfer_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    transfer_id: Mapped[str] = mapped_column(ForeignKey("treasury_check_transfers.id", ondelete="RESTRICT"), nullable=False, index=True)
    event_code: Mapped[str] = mapped_column(String(40), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    evidence_reference: Mapped[str | None] = mapped_column(String(240))
    memo: Mapped[str | None] = mapped_column(Text)


class ThirdPartyAccountingRule(Base, TimestampMixin):
    """Organization- and currency-scoped accounting mappings for standalone obligations."""
    __tablename__ = "third_party_accounting_rules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    accounts_payable_account_id: Mapped[str] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    expense_account_id: Mapped[str] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    cash_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    bank_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "currency", name="uq_third_party_rule_org_currency"),
    )


class ThirdPartyPayment(Base, TimestampMixin):
    """Cash/bank payment made against one or more third-party obligations."""
    __tablename__ = "third_party_payments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    payee_account_id: Mapped[str] = mapped_column(
        ForeignKey("third_party_payee_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    payment_no: Mapped[str] = mapped_column(String(100), nullable=False)
    payment_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    method: Mapped[str] = mapped_column(String(24), nullable=False)
    treasury_check_id: Mapped[str | None] = mapped_column(
        ForeignKey("treasury_checks.id", ondelete="RESTRICT"), unique=True
    )
    status: Mapped[str] = mapped_column(String(24), default="posted", nullable=False)
    accounting_journal_entry_id: Mapped[str | None] = mapped_column(
        ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True
    )
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("organization_id", "payment_no", name="uq_third_party_payment_org_no"),
    )


class ThirdPartyPaymentAllocation(Base):
    __tablename__ = "third_party_payment_allocations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    payment_id: Mapped[str] = mapped_column(
        ForeignKey("third_party_payments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    obligation_id: Mapped[str] = mapped_column(
        ForeignKey("third_party_obligations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    __table_args__ = (
        UniqueConstraint("payment_id", "obligation_id", name="uq_third_party_payment_obligation"),
    )


class ThirdPartyPayeeAccount(Base, TimestampMixin):
    """Organization-scoped commercial relationship for a non-supplier payee."""
    __tablename__ = "third_party_payee_accounts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    person_id: Mapped[str] = mapped_column(
        ForeignKey("people.id", ondelete="RESTRICT"), nullable=False
    )
    account_code: Mapped[str] = mapped_column(String(60), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("organization_id", "account_code", name="uq_third_party_payee_org_code"),
        UniqueConstraint("organization_id", "person_id", name="uq_third_party_payee_org_person"),
    )


class ThirdPartyObligation(Base, TimestampMixin):
    """Standalone liability document for payees without a supplier purchase invoice."""
    __tablename__ = "third_party_obligations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    payee_account_id: Mapped[str] = mapped_column(
        ForeignKey("third_party_payee_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    obligation_no: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    source_type: Mapped[str | None] = mapped_column(String(80))
    source_id: Mapped[str | None] = mapped_column(String(80))
    issue_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    due_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    accounting_journal_entry_id: Mapped[str | None] = mapped_column(
        ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True
    )
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("organization_id", "obligation_no", name="uq_third_party_obligation_org_no"),
        UniqueConstraint("accounting_journal_entry_id", name="uq_third_party_obligation_journal"),
        Index("ix_third_party_obligation_org_status_due", "organization_id", "status", "due_date"),
    )


class StockItem(Base, TimestampMixin):
    """Sellable or consumable stock-keeping unit within one organization."""
    __tablename__ = "stock_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    sku: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    item_type: Mapped[str] = mapped_column(String(30), default="product", nullable=False)
    base_unit: Mapped[str] = mapped_column(String(20), default="meter", nullable=False)
    tracks_lot: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    tracks_serial: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "sku", name="uq_stock_item_org_sku"),)


class StockLocation(Base, TimestampMixin):
    __tablename__ = "stock_locations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    location_type: Mapped[str] = mapped_column(String(30), default="warehouse", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_stock_location_org_code"),)


class InventoryLot(Base, TimestampMixin):
    """Physical lot/roll identity; quantity fields use the item's base unit."""
    __tablename__ = "inventory_lots"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False, index=True)
    location_id: Mapped[str] = mapped_column(ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False, index=True)
    lot_code: Mapped[str] = mapped_column(String(100), nullable=False)
    color_code: Mapped[str | None] = mapped_column(String(80))
    quantity_received: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    quantity_on_hand: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    quantity_reserved: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), default=0, nullable=False)
    quality_status: Mapped[str] = mapped_column(String(24), default="available", nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("organization_id", "lot_code", name="uq_inventory_lot_org_code"), Index("ix_inventory_lot_item_location", "stock_item_id", "location_id"))


class InventoryMovement(Base):
    """Append-only stock ledger; corrections use compensating movements."""
    __tablename__ = "inventory_movements"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False, index=True)
    movement_type: Mapped[str] = mapped_column(String(30), nullable=False)
    quantity_delta: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    from_location_id: Mapped[str | None] = mapped_column(ForeignKey("stock_locations.id", ondelete="RESTRICT"))
    to_location_id: Mapped[str | None] = mapped_column(ForeignKey("stock_locations.id", ondelete="RESTRICT"))
    source_type: Mapped[str | None] = mapped_column(String(60))
    source_id: Mapped[str | None] = mapped_column(String(80))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (Index("ix_inventory_movement_org_time", "organization_id", "occurred_at"),)


class InventoryTransfer(Base, TimestampMixin):
    __tablename__ = "inventory_transfers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    transfer_no: Mapped[str] = mapped_column(String(100), nullable=False)
    source_location_id: Mapped[str] = mapped_column(ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False)
    destination_location_id: Mapped[str] = mapped_column(ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("organization_id", "transfer_no", name="uq_inventory_transfer_org_no"),)


class InventoryTransferLine(Base):
    __tablename__ = "inventory_transfer_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    transfer_id: Mapped[str] = mapped_column(ForeignKey("inventory_transfers.id", ondelete="CASCADE"), nullable=False, index=True)
    source_lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    received_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), default=0, nullable=False)
    __table_args__ = (UniqueConstraint("transfer_id", "source_lot_id", name="uq_inventory_transfer_lot"),)


class InventoryTransferReceiptLine(Base):
    __tablename__ = "inventory_transfer_receipt_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    transfer_line_id: Mapped[str] = mapped_column(ForeignKey("inventory_transfer_lines.id", ondelete="RESTRICT"), nullable=False, index=True)
    destination_lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False, unique=True)
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class InventoryCount(Base, TimestampMixin):
    __tablename__ = "inventory_counts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    location_id: Mapped[str] = mapped_column(ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False, index=True)
    count_no: Mapped[str] = mapped_column(String(100), nullable=False)
    scope_type: Mapped[str] = mapped_column(String(16), default="location", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="open", nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("organization_id", "count_no", name="uq_inventory_count_org_no"),)


class InventoryCountLine(Base):
    __tablename__ = "inventory_count_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    count_id: Mapped[str] = mapped_column(ForeignKey("inventory_counts.id", ondelete="CASCADE"), nullable=False, index=True)
    lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False)
    system_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    counted_quantity: Mapped[object | None] = mapped_column(__import__("sqlalchemy").Numeric(18, 3))
    variance_quantity: Mapped[object | None] = mapped_column(__import__("sqlalchemy").Numeric(18, 3))
    notes: Mapped[str | None] = mapped_column(Text)
    counted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    counted_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("count_id", "lot_id", name="uq_inventory_count_lot"),)


class InventoryReservation(Base, TimestampMixin):
    __tablename__ = "inventory_reservations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False, index=True)
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    reserved_for_type: Mapped[str] = mapped_column(String(40), nullable=False)
    reserved_for_id: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (Index("ix_inventory_reservation_org_status", "organization_id", "status"),)


class CustomerAccount(Base, TimestampMixin):
    """Organization-scoped commercial relationship with a person."""
    __tablename__ = "customer_accounts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("people.id", ondelete="RESTRICT"), nullable=False)
    account_code: Mapped[str] = mapped_column(String(60), nullable=False)
    relationship_type: Mapped[str] = mapped_column(String(30), default="customer", nullable=False)
    relationship_status: Mapped[str] = mapped_column(String(30), default="new", nullable=False)
    credit_limit_minor: Mapped[int] = mapped_column(default=0, nullable=False)
    credit_currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)
    credit_control_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    payment_terms_days: Mapped[int] = mapped_column(default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "account_code", name="uq_customer_account_org_code"), UniqueConstraint("organization_id", "person_id", "relationship_type", name="uq_customer_account_person_type"))


class PriceList(Base, TimestampMixin):
    __tablename__ = "price_lists"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)
    customer_account_id: Mapped[str | None] = mapped_column(ForeignKey("customer_accounts.id", ondelete="CASCADE"))
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_price_list_org_code"),)


class PriceListItem(Base):
    __tablename__ = "price_list_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    price_list_id: Mapped[str] = mapped_column(ForeignKey("price_lists.id", ondelete="CASCADE"), nullable=False, index=True)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False, index=True)
    minimum_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), default=1, nullable=False)
    unit_price_minor: Mapped[int] = mapped_column(nullable=False)
    __table_args__ = (UniqueConstraint("price_list_id", "stock_item_id", "minimum_quantity", name="uq_price_list_item_tier"),)


class SalesOrder(Base, TimestampMixin):
    __tablename__ = "sales_orders"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    customer_account_id: Mapped[str] = mapped_column(ForeignKey("customer_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    order_no: Mapped[str] = mapped_column(String(80), nullable=False)
    order_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    credit_approval_status: Mapped[str] = mapped_column(String(24), default="not_required", nullable=False)
    credit_decided_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    credit_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    credit_decision_reason: Mapped[str | None] = mapped_column(Text)
    subtotal_minor: Mapped[int] = mapped_column(default=0, nullable=False)
    total_minor: Mapped[int] = mapped_column(default=0, nullable=False)
    requested_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("organization_id", "order_no", name="uq_sales_order_org_no"),)


class SalesOrderLine(Base):
    __tablename__ = "sales_order_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    sales_order_id: Mapped[str] = mapped_column(ForeignKey("sales_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(String(300))
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    unit_price_minor: Mapped[int] = mapped_column(nullable=False)
    line_total_minor: Mapped[int] = mapped_column(nullable=False)
    currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)


class SalesOrderLineReservation(Base):
    __tablename__ = "sales_order_line_reservations"
    sales_order_line_id: Mapped[str] = mapped_column(ForeignKey("sales_order_lines.id", ondelete="CASCADE"), primary_key=True)
    inventory_reservation_id: Mapped[str] = mapped_column(ForeignKey("inventory_reservations.id", ondelete="RESTRICT"), primary_key=True)


class SalesDocumentSequence(Base, TimestampMixin):
    """Organization-scoped sequence; the organization row is locked during allocation."""
    __tablename__ = "sales_document_sequences"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    document_type: Mapped[str] = mapped_column(String(24), nullable=False)
    fiscal_year: Mapped[int] = mapped_column(nullable=False)
    branch_key: Mapped[str] = mapped_column(String(36), default="GLOBAL", nullable=False)
    next_number: Mapped[int] = mapped_column(default=1, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "document_type", "fiscal_year", "branch_key", name="uq_sales_doc_sequence_scope"),)


class SalesInvoice(Base, TimestampMixin):
    __tablename__ = "sales_invoices"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    sales_order_id: Mapped[str] = mapped_column(ForeignKey("sales_orders.id", ondelete="RESTRICT"), nullable=False, unique=True)
    customer_account_id: Mapped[str] = mapped_column(ForeignKey("customer_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    invoice_no: Mapped[str] = mapped_column(String(100), nullable=False)
    invoice_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    due_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="issued", nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    customer_name_snapshot: Mapped[str] = mapped_column(String(240), nullable=False)
    subtotal_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    discount_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    taxable_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tax_rate_bps: Mapped[int] = mapped_column(default=0, nullable=False)
    tax_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    freight_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    salesperson_person_id: Mapped[str | None] = mapped_column(ForeignKey("people.id", ondelete="SET NULL"))
    commission_rate_bps: Mapped[int] = mapped_column(default=0, nullable=False)
    commission_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    accounting_journal_entry_id: Mapped[str | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("organization_id", "invoice_no", name="uq_sales_invoice_org_no"),)


class SalesInvoiceAccountingRule(Base, TimestampMixin):
    """Organization-specific ledger mapping for issuing sales invoices."""
    __tablename__ = "sales_invoice_accounting_rules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True)
    receivable_account_id: Mapped[str] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False)
    sales_revenue_account_id: Mapped[str] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False)
    tax_payable_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    freight_revenue_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    commission_expense_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    commission_payable_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    cash_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    bank_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    recovered_scrap_cogs_expense_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class CustomerReceipt(Base, TimestampMixin):
    """Customer cash/bank receipt; may be allocated across invoices over time."""
    __tablename__ = "customer_receipts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    customer_account_id: Mapped[str] = mapped_column(ForeignKey("customer_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    receipt_no: Mapped[str] = mapped_column(String(100), nullable=False)
    receipt_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    method: Mapped[str] = mapped_column(String(20), nullable=False)  # cash | bank
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(160))
    memo: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("organization_id", "receipt_no", name="uq_customer_receipt_org_no"),)


class CustomerReceiptAllocation(Base):
    __tablename__ = "customer_receipt_allocations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    receipt_id: Mapped[str] = mapped_column(ForeignKey("customer_receipts.id", ondelete="RESTRICT"), nullable=False, index=True)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("sales_invoices.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    journal_entry_id: Mapped[str] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=False, unique=True)
    allocated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    allocated_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("receipt_id", "invoice_id", name="uq_receipt_invoice_allocation"),)


class SalesReturn(Base, TimestampMixin):
    """Physical customer return under inspection; accepted returns become credit notes."""
    __tablename__ = "sales_returns"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    invoice_id: Mapped[str] = mapped_column(ForeignKey("sales_invoices.id", ondelete="RESTRICT"), nullable=False, index=True)
    location_id: Mapped[str] = mapped_column(ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False)
    return_no: Mapped[str] = mapped_column(String(100), nullable=False)
    return_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="inspection_pending", nullable=False)
    subtotal_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    discount_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    taxable_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tax_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    credit_journal_entry_id: Mapped[str | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True)
    inspection_decision: Mapped[str | None] = mapped_column(String(24))
    inspection_reason: Mapped[str | None] = mapped_column(Text)
    inspected_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("organization_id", "return_no", name="uq_sales_return_org_no"),)


class SalesReturnLine(Base):
    __tablename__ = "sales_return_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    sales_return_id: Mapped[str] = mapped_column(ForeignKey("sales_returns.id", ondelete="CASCADE"), nullable=False, index=True)
    invoice_line_id: Mapped[str] = mapped_column(ForeignKey("sales_invoice_lines.id", ondelete="RESTRICT"), nullable=False)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False)
    inventory_lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    gross_credit_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)


class SalesInvoiceLine(Base, TimestampMixin):
    __tablename__ = "sales_invoice_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("sales_invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    sales_order_line_id: Mapped[str] = mapped_column(ForeignKey("sales_order_lines.id", ondelete="RESTRICT"), nullable=False)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False)
    description_snapshot: Mapped[str | None] = mapped_column(String(300))
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    unit_price_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)


class ProductionOrder(Base, TimestampMixin):
    __tablename__ = "production_orders"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    order_no: Mapped[str] = mapped_column(String(80), nullable=False)
    output_stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False)
    sales_order_id: Mapped[str | None] = mapped_column(ForeignKey("sales_orders.id", ondelete="SET NULL"))
    planned_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    completed_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), default=0, nullable=False)
    base_unit: Mapped[str] = mapped_column(String(20), default="meter", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    planned_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("organization_id", "order_no", name="uq_production_order_org_no"),)


class ProductionOperation(Base):
    __tablename__ = "production_operations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    production_order_id: Mapped[str] = mapped_column(ForeignKey("production_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    sequence_no: Mapped[int] = mapped_column(nullable=False)
    operation_code: Mapped[str] = mapped_column(String(60), nullable=False)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    processing_type: Mapped[str] = mapped_column(String(40), nullable=False)
    processor_person_id: Mapped[str | None] = mapped_column(ForeignKey("people.id", ondelete="SET NULL"))
    is_outsourced: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    actual_input_quantity: Mapped[object | None] = mapped_column(__import__("sqlalchemy").Numeric(18, 3))
    output_quantity: Mapped[object | None] = mapped_column(__import__("sqlalchemy").Numeric(18, 3))
    waste_quantity: Mapped[object | None] = mapped_column(__import__("sqlalchemy").Numeric(18, 3))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("production_order_id", "sequence_no", name="uq_production_operation_sequence"),)


class ProductionWasteDisposition(Base):
    """Append-only classification of measured production process waste."""
    __tablename__ = "production_waste_dispositions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    operation_id: Mapped[str] = mapped_column(ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False, index=True)
    reference: Mapped[str] = mapped_column(String(100), nullable=False)
    disposition: Mapped[str] = mapped_column(String(24), nullable=False)
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    recovered_stock_item_id: Mapped[str | None] = mapped_column(ForeignKey("stock_items.id", ondelete="RESTRICT"))
    recovered_lot_id: Mapped[str | None] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), unique=True)
    reason: Mapped[str | None] = mapped_column(String(500))
    valuation_amount_minor: Mapped[int | None] = mapped_column(BigInteger)
    currency: Mapped[str | None] = mapped_column(String(12))
    accounting_journal_entry_id: Mapped[str | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "reference", name="uq_production_waste_org_reference"),
        Index("ix_production_waste_operation", "operation_id"),
    )


class RecoveredScrapStockExit(Base):
    """Auditable quantity and carrying-value exit from a recovered scrap lot."""
    __tablename__ = "recovered_scrap_stock_exits"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    waste_disposition_id: Mapped[str] = mapped_column(ForeignKey("production_waste_dispositions.id", ondelete="RESTRICT"), nullable=False, index=True)
    lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False, index=True)
    reference: Mapped[str] = mapped_column(String(120), nullable=False)
    exit_type: Mapped[str] = mapped_column(String(24), nullable=False)
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    invoice_id: Mapped[str | None] = mapped_column(ForeignKey("sales_invoices.id", ondelete="RESTRICT"))
    journal_entry_id: Mapped[str] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=False)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "reference", name="uq_recovered_scrap_exit_org_reference"),
        Index("ix_recovered_scrap_exit_lot", "lot_id", "created_at"),
    )


class ProductionMaterialRequirement(Base):
    __tablename__ = "production_material_requirements"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    production_order_id: Mapped[str] = mapped_column(ForeignKey("production_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False)
    required_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    issued_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), default=0, nullable=False)
    base_unit: Mapped[str] = mapped_column(String(20), default="meter", nullable=False)


class ProductionOutputReceipt(Base):
    __tablename__ = "production_output_receipts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    production_order_id: Mapped[str] = mapped_column(ForeignKey("production_orders.id", ondelete="RESTRICT"), nullable=False, index=True)
    operation_id: Mapped[str] = mapped_column(ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False)
    inventory_lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False, unique=True)
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    quality_status: Mapped[str] = mapped_column(String(24), default="pending_inspection", nullable=False)
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    inspected_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    inspection_memo: Mapped[str | None] = mapped_column(Text)


class ProductionSubcontractorDispatch(Base, TimestampMixin):
    """One source lot placed in a named subcontractor's physical custody."""
    __tablename__ = "production_subcontractor_dispatches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    production_order_id: Mapped[str] = mapped_column(ForeignKey("production_orders.id", ondelete="RESTRICT"), nullable=False, index=True)
    operation_id: Mapped[str] = mapped_column(ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False, index=True)
    subcontractor_person_id: Mapped[str] = mapped_column(ForeignKey("people.id", ondelete="RESTRICT"), nullable=False, index=True)
    source_lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False)
    custody_lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False, unique=True)
    dispatch_no: Mapped[str] = mapped_column(String(100), nullable=False)
    dispatched_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    returned_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), default=0, nullable=False)
    loss_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), default=0, nullable=False)
    service_charge_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="in_custody", nullable=False)
    dispatched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("organization_id", "dispatch_no", name="uq_prod_subcontract_dispatch_no"),)


class ProductionSubcontractorReturn(Base):
    """Append-only partial return and process-loss record."""
    __tablename__ = "production_subcontractor_returns"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    dispatch_id: Mapped[str] = mapped_column(ForeignKey("production_subcontractor_dispatches.id", ondelete="RESTRICT"), nullable=False, index=True)
    returned_lot_id: Mapped[str | None] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), unique=True)
    returned_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    loss_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), default=0, nullable=False)
    returned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    received_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)


class SupplierAccount(Base, TimestampMixin):
    """Organization-scoped supplier relationship and commercial terms."""
    __tablename__ = "supplier_accounts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("people.id", ondelete="RESTRICT"), nullable=False)
    account_code: Mapped[str] = mapped_column(String(60), nullable=False)
    supplier_type: Mapped[str] = mapped_column(String(40), default="supplier", nullable=False)
    payment_terms_days: Mapped[int] = mapped_column(default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("organization_id", "account_code", name="uq_supplier_org_code"), UniqueConstraint("organization_id", "person_id", name="uq_supplier_org_person"))


class PurchaseOrder(Base, TimestampMixin):
    """Supplier purchase commitment; receiving is recorded separately."""
    __tablename__ = "purchase_orders"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    supplier_account_id: Mapped[str] = mapped_column(ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    order_no: Mapped[str] = mapped_column(String(100), nullable=False)
    order_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    currency: Mapped[str] = mapped_column(String(12), default="IRR", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    subtotal_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("organization_id", "order_no", name="uq_purchase_order_org_no"),)


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    purchase_order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False)
    description: Mapped[str | None] = mapped_column(String(300))
    ordered_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    unit_price_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)


class PurchaseReceipt(Base, TimestampMixin):
    """Physical receipt from a supplier, independent from supplier invoicing."""
    __tablename__ = "purchase_receipts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    purchase_order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False, index=True)
    receipt_no: Mapped[str] = mapped_column(String(100), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="inspection_pending", nullable=False)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    notes: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("organization_id", "receipt_no", name="uq_purchase_receipt_org_no"),)


class PurchaseReceiptLine(Base):
    __tablename__ = "purchase_receipt_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    receipt_id: Mapped[str] = mapped_column(ForeignKey("purchase_receipts.id", ondelete="CASCADE"), nullable=False, index=True)
    purchase_order_line_id: Mapped[str] = mapped_column(ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False)
    inventory_lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    accepted_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), default=0, nullable=False)
    rejected_quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), default=0, nullable=False)
    unit_cost_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    landed_cost_minor_per_unit: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 6), default=0, nullable=False)


class PurchaseLandedCost(Base, TimestampMixin):
    """A separately invoiced freight/insurance/customs charge allocated to one receipt."""
    __tablename__ = "purchase_landed_costs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    receipt_id: Mapped[str] = mapped_column(ForeignKey("purchase_receipts.id", ondelete="RESTRICT"), nullable=False, index=True)
    reference: Mapped[str] = mapped_column(String(120), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    journal_entry_id: Mapped[str] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=False, unique=True)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("organization_id", "reference", name="uq_purchase_landed_cost_reference"),)


class PurchaseLandedCostAllocation(Base):
    __tablename__ = "purchase_landed_cost_allocations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    landed_cost_id: Mapped[str] = mapped_column(ForeignKey("purchase_landed_costs.id", ondelete="CASCADE"), nullable=False, index=True)
    receipt_line_id: Mapped[str] = mapped_column(ForeignKey("purchase_receipt_lines.id", ondelete="RESTRICT"), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    __table_args__ = (UniqueConstraint("landed_cost_id", "receipt_line_id", name="uq_landed_cost_receipt_line"),)


class SupplierBill(Base, TimestampMixin):
    """Supplier invoice recognized as an accounts-payable liability."""
    __tablename__ = "supplier_bills"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    supplier_account_id: Mapped[str] = mapped_column(ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    purchase_order_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_orders.id", ondelete="RESTRICT"))
    supplier_invoice_no: Mapped[str] = mapped_column(String(100), nullable=False)
    invoice_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    due_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    subtotal_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tax_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    accounting_journal_entry_id: Mapped[str | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("organization_id", "supplier_account_id", "supplier_invoice_no", name="uq_supplier_bill_invoice_no"),)


class SupplierBillLine(Base):
    __tablename__ = "supplier_bill_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    supplier_bill_id: Mapped[str] = mapped_column(ForeignKey("supplier_bills.id", ondelete="CASCADE"), nullable=False, index=True)
    purchase_order_line_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"))
    production_subcontractor_dispatch_id: Mapped[str | None] = mapped_column(
        ForeignKey("production_subcontractor_dispatches.id", ondelete="RESTRICT"), unique=True
    )
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    unit_price_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)




class SupplierReturn(Base, TimestampMixin):
    """Physical goods returned to the supplier; financial credit is separate."""
    __tablename__ = "supplier_returns"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    supplier_account_id: Mapped[str] = mapped_column(ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    return_no: Mapped[str] = mapped_column(String(100), nullable=False)
    returned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    landed_cost_reversal_journal_entry_id: Mapped[str | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True)
    __table_args__ = (UniqueConstraint("organization_id", "return_no", name="uq_supplier_return_org_no"),)


class SupplierReturnLine(Base):
    __tablename__ = "supplier_return_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    supplier_return_id: Mapped[str] = mapped_column(ForeignKey("supplier_returns.id", ondelete="CASCADE"), nullable=False, index=True)
    inventory_lot_id: Mapped[str] = mapped_column(ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[object] = mapped_column(__import__("sqlalchemy").Numeric(18, 3), nullable=False)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)


class SupplierCreditNote(Base, TimestampMixin):
    """Supplier-issued credit/debit adjustment reducing an open payable."""
    __tablename__ = "supplier_credit_notes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    supplier_account_id: Mapped[str] = mapped_column(ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    supplier_bill_id: Mapped[str] = mapped_column(ForeignKey("supplier_bills.id", ondelete="RESTRICT"), nullable=False, index=True)
    supplier_return_id: Mapped[str | None] = mapped_column(ForeignKey("supplier_returns.id", ondelete="RESTRICT"), unique=True)
    credit_note_no: Mapped[str] = mapped_column(String(100), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    subtotal_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tax_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    accounting_journal_entry_id: Mapped[str | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("organization_id", "supplier_account_id", "credit_note_no", name="uq_supplier_credit_note_no"),)


class SupplierClaim(Base, TimestampMixin):
    """Track supplier quality, shortage, damage and commercial claims."""
    __tablename__ = "supplier_claims"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    supplier_account_id: Mapped[str] = mapped_column(ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    purchase_order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False, index=True)
    purchase_receipt_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_receipts.id", ondelete="RESTRICT"), index=True)
    supplier_return_id: Mapped[str | None] = mapped_column(ForeignKey("supplier_returns.id", ondelete="RESTRICT"), index=True)
    supplier_bill_id: Mapped[str | None] = mapped_column(ForeignKey("supplier_bills.id", ondelete="RESTRICT"), index=True)
    supplier_credit_note_id: Mapped[str | None] = mapped_column(ForeignKey("supplier_credit_notes.id", ondelete="RESTRICT"))
    claim_no: Mapped[str] = mapped_column(String(100), nullable=False)
    claim_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="open", nullable=False)
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    requested_amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    approved_amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    resolution: Mapped[str | None] = mapped_column(Text)
    follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (
        UniqueConstraint("organization_id", "supplier_account_id", "claim_no", name="uq_supplier_claim_no"),
        UniqueConstraint("supplier_credit_note_id", name="uq_supplier_claim_credit_note"),
    )


class SupplierClaimEvidence(Base):
    __tablename__ = "supplier_claim_evidence"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    supplier_claim_id: Mapped[str] = mapped_column(ForeignKey("supplier_claims.id", ondelete="CASCADE"), nullable=False, index=True)
    evidence_type: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    storage_key: Mapped[str | None] = mapped_column(String(500))
    external_reference: Mapped[str | None] = mapped_column(String(1000))
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class SupplierClaimActivity(Base):
    __tablename__ = "supplier_claim_activities"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    supplier_claim_id: Mapped[str] = mapped_column(ForeignKey("supplier_claims.id", ondelete="CASCADE"), nullable=False, index=True)
    activity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    direction: Mapped[str | None] = mapped_column(String(12))
    channel: Mapped[str | None] = mapped_column(String(24))
    subject: Mapped[str | None] = mapped_column(String(240))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    next_follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class SupplierPayment(Base, TimestampMixin):
    __tablename__ = "supplier_payments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    supplier_account_id: Mapped[str] = mapped_column(ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    payment_no: Mapped[str] = mapped_column(String(100), nullable=False)
    payment_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False)
    method: Mapped[str] = mapped_column(String(24), nullable=False)
    treasury_check_id: Mapped[str | None] = mapped_column(ForeignKey("treasury_checks.id", ondelete="RESTRICT"), unique=True)
    status: Mapped[str] = mapped_column(String(24), default="posted", nullable=False)
    accounting_journal_entry_id: Mapped[str | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    memo: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("organization_id", "payment_no", name="uq_supplier_payment_org_no"),)


class SupplierPaymentAllocation(Base):
    __tablename__ = "supplier_payment_allocations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    payment_id: Mapped[str] = mapped_column(ForeignKey("supplier_payments.id", ondelete="RESTRICT"), nullable=False, index=True)
    supplier_bill_id: Mapped[str] = mapped_column(ForeignKey("supplier_bills.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    __table_args__ = (UniqueConstraint("payment_id", "supplier_bill_id", name="uq_supplier_payment_bill"),)


class SupplierAccountingRule(Base, TimestampMixin):
    __tablename__ = "supplier_accounting_rules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True)
    accounts_payable_account_id: Mapped[str] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False)
    purchase_expense_account_id: Mapped[str] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False)
    production_wip_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    raw_material_inventory_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    purchase_price_variance_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    finished_goods_inventory_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    production_waste_expense_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    recoverable_waste_inventory_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    tax_receivable_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    cash_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    bank_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    received_check_account_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="RESTRICT"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Currency(Base, TimestampMixin):
    """Currency registry; minor units are explicit and never inferred from symbols."""
    __tablename__ = "currencies"
    code: Mapped[str] = mapped_column(String(12), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    currency_kind: Mapped[str] = mapped_column(String(16), default="iso4217", nullable=False)
    minor_unit_digits: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (
        CheckConstraint("currency_kind IN ('iso4217', 'custom')", name="ck_currency_kind"),
        CheckConstraint("minor_unit_digits BETWEEN 0 AND 4", name="ck_currency_minor_digits"),
    )


class OrganizationCurrency(Base, TimestampMixin):
    """Currencies explicitly enabled for one business organization."""
    __tablename__ = "organization_currencies"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    currency_code: Mapped[str] = mapped_column(
        ForeignKey("currencies.code", ondelete="RESTRICT"), nullable=False
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (
        UniqueConstraint("organization_id", "currency_code", name="uq_org_currency_code"),
    )


class OrganizationFinancialSettings(Base, TimestampMixin):
    """Explicit base-currency and rounding policy for an organization."""
    __tablename__ = "organization_financial_settings"
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    base_currency_code: Mapped[str] = mapped_column(
        ForeignKey("currencies.code", ondelete="RESTRICT"), nullable=False
    )
    rounding_mode: Mapped[str] = mapped_column(String(24), default="ROUND_HALF_UP", nullable=False)
    updated_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (
        CheckConstraint(
            "rounding_mode IN ('ROUND_HALF_UP', 'ROUND_HALF_EVEN', 'ROUND_DOWN')",
            name="ck_org_financial_rounding_mode",
        ),
    )


class ExchangeRate(Base, TimestampMixin):
    """Approved, immutable quote-per-one-base exchange-rate snapshot."""
    __tablename__ = "exchange_rates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    base_currency_code: Mapped[str] = mapped_column(
        ForeignKey("currencies.code", ondelete="RESTRICT"), nullable=False
    )
    quote_currency_code: Mapped[str] = mapped_column(
        ForeignKey("currencies.code", ondelete="RESTRICT"), nullable=False
    )
    rate: Mapped[Decimal] = mapped_column(Numeric(30, 12), nullable=False)
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_code: Mapped[str] = mapped_column(String(80), default="manual", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint("rate > 0", name="ck_exchange_rate_positive"),
        CheckConstraint(
            "base_currency_code <> quote_currency_code OR rate = 1",
            name="ck_exchange_rate_identity_pair",
        ),
        CheckConstraint(
            "status IN ('draft', 'approved', 'rejected')",
            name="ck_exchange_rate_status",
        ),
        UniqueConstraint(
            "organization_id", "base_currency_code", "quote_currency_code",
            "effective_at", "source_code", name="uq_exchange_rate_org_pair_time_source",
        ),
        Index(
            "ix_exchange_rate_org_pair_effective",
            "organization_id", "base_currency_code", "quote_currency_code", "effective_at",
        ),
    )
