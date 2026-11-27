"""Controlled bank-statement reconciliation against posted treasury journals."""
from __future__ import annotations

from datetime import date, datetime, time, timezone
import csv
import hashlib
import json
from io import BytesIO, StringIO

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from .db import session_scope
from .security import has_permission
from .models import (
    AuditEvent,
    BankStatement,
    Branch,
    BankStatementLine,
    BankMatch,
    BankStatementImport,
    BankReconciliationAdjustment,
    BankReconciliationSnapshot,
    JournalEntry,
    JournalLine,
    LedgerAccount,
    TreasuryCheck,
    TreasuryCheckEvent,
)


class BankReconciliationError(ValueError):
    """A bank statement operation violates reconciliation rules."""


def _utc_comparable(value: datetime) -> datetime:
    """Normalize SQLite-naive and PostgreSQL-aware timestamps for safe comparisons."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _utc_calendar_date(value: datetime):
    """Statement dates are inclusive calendar dates, not instant cutoffs."""
    return _utc_comparable(value).date()


def _signed_event_amount(event: TreasuryCheckEvent, check: TreasuryCheck) -> int:
    amount = int(event.amount_minor or 0)
    if amount <= 0:
        raise BankReconciliationError("Treasury event has no positive amount.")
    signs = {
        ("received", "clear"): 1,
        ("issued", "issued_clear"): -1,
        ("received", "bounce"): -1,
        ("issued", "issued_bounce"): 1,
    }
    sign = signs.get((check.direction, event.event_code))
    if sign is None:
        raise BankReconciliationError("This treasury event is not eligible for bank reconciliation.")
    return sign * amount


def create_bank_statement(
    *,
    organization_id: str,
    ledger_account_id: str,
    statement_reference: str,
    statement_date: datetime,
    currency: str,
    opening_balance_minor: int,
    closing_balance_minor: int,
    period_start: datetime | None = None,
    branch_id: str | None = None,
    imported_by: str | None = None,
    memo: str | None = None,
) -> str:
    reference = statement_reference.strip()
    if not reference:
        raise BankReconciliationError("Statement reference is required.")
    if statement_date.tzinfo is None or statement_date.utcoffset() is None:
        raise BankReconciliationError("Statement date must include a timezone.")
    period_start = period_start or statement_date
    if period_start.tzinfo is None or period_start.utcoffset() is None or _utc_calendar_date(period_start) > _utc_calendar_date(statement_date):
        raise BankReconciliationError("Statement period start must be timezone-aware and no later than its end.")
    if not currency or len(currency) > 12:
        raise BankReconciliationError("Statement currency must contain 1 to 12 characters.")
    with session_scope() as db:
        account = db.scalar(select(LedgerAccount).where(
            LedgerAccount.id == ledger_account_id,
            LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True),
        ))
        if account is None or account.account_type != "asset":
            raise BankReconciliationError("Bank ledger account must be an active asset account in this organization.")
        if branch_id is not None:
            branch = db.get(Branch, branch_id)
            if branch is None or branch.organization_id != organization_id:
                raise BankReconciliationError("Statement branch must belong to the selected organization.")
        if account.currency != currency:
            raise BankReconciliationError("Statement currency must match the bank ledger account.")
        statement = BankStatement(
            organization_id=organization_id,
            branch_id=branch_id,
            ledger_account_id=ledger_account_id,
            statement_reference=reference,
            statement_date=statement_date,
            period_start=period_start,
            currency=currency,
            opening_balance_minor=int(opening_balance_minor),
            closing_balance_minor=int(closing_balance_minor),
            status="draft",
            imported_by=imported_by,
            memo=memo,
        )
        db.add(statement)
        db.flush()
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=imported_by,
            event_code="finance.bank_statement.created",
            entity_type="bank_statement",
            entity_id=statement.id,
            details={"reference": reference, "currency": currency},
        ))
        return statement.id


def add_bank_statement_line(
    *,
    statement_id: str,
    line_number: int,
    transaction_date: datetime,
    description: str,
    amount_minor: int,
    currency: str,
    value_date: datetime | None = None,
    bank_reference: str | None = None,
    memo: str | None = None,
) -> str:
    if int(amount_minor) == 0:
        raise BankReconciliationError("Zero-value bank statement lines are not allowed.")
    if int(line_number) <= 0:
        raise BankReconciliationError("Statement line number must be positive.")
    if not description.strip():
        raise BankReconciliationError("Statement line description is required.")
    if transaction_date.tzinfo is None or transaction_date.utcoffset() is None:
        raise BankReconciliationError("Bank transaction date must include a timezone.")
    if value_date is not None and (value_date.tzinfo is None or value_date.utcoffset() is None):
        raise BankReconciliationError("Bank value date must include a timezone.")
    if len(description.strip()) > 500 or (bank_reference is not None and len(bank_reference) > 160):
        raise BankReconciliationError("Bank line description or reference exceeds its supported length.")
    with session_scope() as db:
        statement = db.scalar(
            select(BankStatement).where(BankStatement.id == statement_id).with_for_update()
        )
        if statement is None or statement.status != "draft":
            raise BankReconciliationError("Only an existing draft statement accepts new lines.")
        if not (_utc_comparable(statement.period_start).date() <= _utc_comparable(transaction_date).date() <= _utc_comparable(statement.statement_date).date()):
            raise BankReconciliationError("Bank transaction date must fall within the stored statement period.")
        if currency != statement.currency:
            raise BankReconciliationError("Statement line currency does not match the statement.")
        line = BankStatementLine(
            statement_id=statement_id,
            line_number=int(line_number),
            transaction_date=transaction_date,
            value_date=value_date,
            description=description.strip(),
            bank_reference=bank_reference,
            amount_minor=int(amount_minor),
            currency=currency,
            match_status="unmatched",
            memo=memo,
        )
        db.add(line)
        db.flush()
        return line.id


def suggest_bank_statement_matches(statement_id: str, date_tolerance_days: int = 5) -> list[dict]:
    """Return ranked candidates; suggestions never reconcile or mutate data."""
    with session_scope() as db:
        statement = db.get(BankStatement, statement_id)
        if statement is None:
            raise BankReconciliationError("Bank statement was not found.")
        lines = list(db.scalars(select(BankStatementLine).where(
            BankStatementLine.statement_id == statement_id,
            BankStatementLine.match_status == "unmatched",
        ).order_by(BankStatementLine.line_number)))
        joined = db.execute(
            select(TreasuryCheckEvent, TreasuryCheck, JournalEntry)
            .join(TreasuryCheck, TreasuryCheck.id == TreasuryCheckEvent.check_id)
            .join(JournalEntry, JournalEntry.id == TreasuryCheckEvent.accounting_journal_entry_id)
            .where(
                TreasuryCheck.organization_id == statement.organization_id,
                TreasuryCheckEvent.event_code.in_(
                    ["clear", "issued_clear", "bounce", "issued_bounce"]
                ),
                JournalEntry.status == "posted",
            )
        ).all()
        bank_posted_journals = set(db.scalars(select(JournalLine.journal_entry_id).where(
            JournalLine.account_id == statement.ledger_account_id
        )))
        results = []
        for line in lines:
            candidates = []
            for event, check, journal in joined:
                if journal.id not in bank_posted_journals:
                    continue
                if check.currency != line.currency:
                    continue
                try:
                    expected = _signed_event_amount(event, check)
                except BankReconciliationError:
                    continue
                if expected != int(line.amount_minor):
                    continue
                days = abs((line.transaction_date.date() - event.occurred_at.date()).days)
                if days > int(date_tolerance_days):
                    continue
                text_blob = f"{line.description} {line.bank_reference or ''}".casefold()
                exact_reference = check.check_number.casefold() in text_blob
                candidates.append({
                    "event_id": event.id,
                    "check_id": check.id,
                    "check_number": check.check_number,
                    "event_code": event.event_code,
                    "journal_entry_id": journal.id,
                    "amount_minor": expected,
                    "date_difference_days": days,
                    "reference_match": exact_reference,
                    "confidence": "high" if exact_reference else "review",
                })
            candidates.sort(key=lambda item: (not item["reference_match"], item["date_difference_days"]))
            results.append({"line_id": line.id, "line_number": line.line_number, "candidates": candidates})
        return results


def confirm_bank_statement_match(
    *,
    line_id: str,
    treasury_event_id: str,
    matched_by: str | None = None,
) -> str:
    """Backward-compatible one-to-one wrapper over the allocation engine."""
    with session_scope() as db:
        line = db.get(BankStatementLine, line_id)
        if line is None:
            raise BankReconciliationError("Bank statement line was not found.")
        amount = abs(int(line.amount_minor))
    confirm_bank_match_allocation(
        line_id=line_id,
        treasury_event_id=treasury_event_id,
        amount_minor=amount,
        matched_by=matched_by,
    )
    return line_id


def ignore_bank_statement_line(
    *,
    line_id: str,
    reason: str,
    actor_user_id: str | None = None,
) -> str:
    explanation = reason.strip()
    if not explanation:
        raise BankReconciliationError("A reason is required to ignore a bank statement line.")
    with session_scope() as db:
        line = db.scalar(
            select(BankStatementLine).where(BankStatementLine.id == line_id).with_for_update()
        )
        if line is None or line.match_status != "unmatched":
            raise BankReconciliationError("Only an unmatched statement line can be ignored.")
        statement = db.scalar(
            select(BankStatement).where(BankStatement.id == line.statement_id).with_for_update()
        )
        if statement is None or statement.status != "draft":
            raise BankReconciliationError("Statement is not open for reconciliation.")
        line.match_status = "ignored"
        line.memo = f"{line.memo or ''}\nIgnored: {explanation}".strip()
        db.add(AuditEvent(
            organization_id=statement.organization_id,
            actor_user_id=actor_user_id,
            event_code="finance.bank_statement.line_ignored",
            entity_type="bank_statement_line",
            entity_id=line.id,
            details={"reason": explanation},
        ))
        return line.id


def finalize_bank_statement(
    statement_id: str,
    reconciled_by: str | None = None,
) -> str:
    with session_scope() as db:
        statement = db.scalar(
            select(BankStatement).where(BankStatement.id == statement_id).with_for_update()
        )
        if statement is None:
            raise BankReconciliationError("Bank statement was not found.")
        if statement.status != "draft":
            raise BankReconciliationError("Only a draft bank statement can be finalized.")
        lines = list(db.scalars(select(BankStatementLine).where(
            BankStatementLine.statement_id == statement_id
        )))
        if not lines:
            raise BankReconciliationError("An empty bank statement cannot be finalized.")
        for line in lines:
            if line.match_status == "ignored":
                continue
            allocated = int(db.scalar(select(
                func.coalesce(func.sum(BankMatch.amount_minor), 0)
            ).where(
                BankMatch.bank_statement_line_id == line.id,
                BankMatch.status == "active",
            )) or 0)
            if line.match_status != "matched" or allocated + (
                abs(int(line.amount_minor)) if line.matched_treasury_event_id is not None else 0
            ) != abs(int(line.amount_minor)):
                raise BankReconciliationError("Every bank statement line must be fully matched or explicitly ignored.")
        calculated_closing = int(statement.opening_balance_minor) + sum(
            int(line.amount_minor) for line in lines
        )
        if calculated_closing != int(statement.closing_balance_minor):
            raise BankReconciliationError("Opening balance plus statement movements does not equal closing balance.")
        report = calculate_bank_reconciliation_report(statement_id=statement.id)
        if report["status"] not in {"balanced", "balanced_with_exceptions"}:
            raise BankReconciliationError(
                "Bank statement cannot be finalized: "
                f"status={report['status']}; opening difference={report['opening_balance_difference_minor']}; "
                f"adjusted difference={report['adjusted_difference_minor']}; "
                f"unmatched bank items={len(report['unmatched_bank_items'])}; "
                f"unmatched ledger items={len(report['unmatched_ledger_items'])}; "
                f"ignored bank items={len(report['ignored_bank_items'])}."
            )
        finalized_at = datetime.now(timezone.utc)
        previous_version = int(db.scalar(select(
            func.coalesce(func.max(BankReconciliationSnapshot.snapshot_version), 0)
        ).where(BankReconciliationSnapshot.statement_id == statement.id)) or 0)
        report_bytes = json.dumps(
            report, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        snapshot = BankReconciliationSnapshot(
            organization_id=statement.organization_id,
            statement_id=statement.id,
            snapshot_version=previous_version + 1,
            period_start=_utc_comparable(statement.period_start),
            period_end=_utc_comparable(statement.statement_date),
            currency=statement.currency,
            reconciliation_status=report["status"],
            report_json=report,
            report_sha256=hashlib.sha256(report_bytes).hexdigest(),
            finalized_by=reconciled_by,
            finalized_at=finalized_at,
        )
        db.add(snapshot)
        db.flush()
        statement.status = "reconciled"
        statement.reconciled_at = finalized_at
        statement.reconciled_by = reconciled_by
        db.add(AuditEvent(
            organization_id=statement.organization_id,
            actor_user_id=reconciled_by,
            event_code="finance.bank_statement.reconciled",
            entity_type="bank_statement",
            entity_id=statement.id,
            details={
                "line_count": len(lines),
                "opening_balance_minor": int(statement.opening_balance_minor),
                "movement_total_minor": sum(int(line.amount_minor) for line in lines),
                "closing_balance_minor": calculated_closing,
                "reconciliation_status": report["status"],
                "snapshot_id": snapshot.id,
                "snapshot_version": snapshot.snapshot_version,
                "snapshot_sha256": snapshot.report_sha256,
                "ignored_bank_movement_minor": report["ignored_bank_movement_minor"],
                "adjusted_difference_minor": report["adjusted_difference_minor"],
            },
        ))
        return statement.id


def confirm_bank_match_allocation(
    *,
    line_id: str,
    treasury_event_id: str,
    amount_minor: int,
    matched_by: str | None = None,
) -> str:
    """Allocate part of a signed bank line to part of a posted treasury event.

    Multiple active allocations may share a line or event. Positive amounts are
    stored; direction is validated against the signed bank movement and GL posting.
    """
    amount = int(amount_minor)
    if amount <= 0:
        raise BankReconciliationError("Bank match allocation must be positive.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        line = db.scalar(
            select(BankStatementLine).where(
                BankStatementLine.id == line_id
            ).with_for_update()
        )
        if line is None:
            raise BankReconciliationError("Bank statement line was not found.")
        if line.match_status == "ignored":
            raise BankReconciliationError("An ignored bank line cannot receive a match allocation.")
        if line.matched_treasury_event_id is not None:
            raise BankReconciliationError("Legacy one-to-one matching already occupies this bank line.")
        statement = db.scalar(
            select(BankStatement).where(
                BankStatement.id == line.statement_id
            ).with_for_update()
        )
        if statement is None or statement.status != "draft":
            raise BankReconciliationError("Statement is not open for reconciliation.")
        event = db.scalar(
            select(TreasuryCheckEvent).where(
                TreasuryCheckEvent.id == treasury_event_id
            ).with_for_update()
        )
        if event is None:
            raise BankReconciliationError("Treasury event was not found.")
        legacy_event_match = db.scalar(select(BankStatementLine.id).where(
            BankStatementLine.matched_treasury_event_id == event.id
        ))
        if legacy_event_match is not None:
            raise BankReconciliationError("Treasury event is already used by legacy one-to-one matching.")
        check = db.scalar(
            select(TreasuryCheck).where(
                TreasuryCheck.id == event.check_id
            ).with_for_update()
        )
        if check is None or check.organization_id != statement.organization_id:
            raise BankReconciliationError("Treasury event belongs to another organization.")
        if check.currency != statement.currency or line.currency != statement.currency:
            raise BankReconciliationError("Check, statement and bank line currencies must match.")
        if event.accounting_journal_entry_id is None:
            raise BankReconciliationError("Treasury event must have a posted journal entry before bank matching.")
        journal = db.scalar(
            select(JournalEntry).where(
                JournalEntry.id == event.accounting_journal_entry_id,
                JournalEntry.organization_id == statement.organization_id,
                JournalEntry.status == "posted",
            )
        )
        if journal is None:
            raise BankReconciliationError("Only a posted journal entry in this organization can be reconciled.")
        if journal.entry_date > statement.statement_date:
            raise BankReconciliationError("A future ledger entry cannot be matched to this bank statement.")
        account = db.scalar(
            select(LedgerAccount).where(
                LedgerAccount.id == statement.ledger_account_id,
                LedgerAccount.organization_id == statement.organization_id,
                LedgerAccount.is_active.is_(True),
                LedgerAccount.account_type == "asset",
                LedgerAccount.currency == statement.currency,
            )
        )
        if account is None:
            raise BankReconciliationError("Statement bank account is no longer eligible for reconciliation.")
        bank_lines = list(db.scalars(select(JournalLine).where(
            JournalLine.journal_entry_id == journal.id,
            JournalLine.account_id == account.id,
        ).with_for_update()))
        if len(bank_lines) != 1:
            raise BankReconciliationError("Treasury event matching requires exactly one bank-account journal line.")
        bank_journal_line = bank_lines[0]
        gl_signed = int(bank_journal_line.debit_minor) - int(bank_journal_line.credit_minor)
        expected_signed = _signed_event_amount(event, check)
        if gl_signed != expected_signed:
            raise BankReconciliationError("Posted bank-account movement does not agree with the treasury event.")
        other_line_match = db.scalar(select(BankMatch.id).where(
            BankMatch.journal_line_id == bank_journal_line.id,
            BankMatch.status == "active",
            BankMatch.treasury_event_id.is_distinct_from(event.id),
        ))
        if other_line_match is not None:
            raise BankReconciliationError("This ledger line is already used by another bank match workflow.")
        if (line.amount_minor > 0) != (expected_signed > 0):
            raise BankReconciliationError("Bank line direction does not agree with the treasury event.")
        line_used = int(db.scalar(select(
            func.coalesce(func.sum(BankMatch.amount_minor), 0)
        ).where(
            BankMatch.bank_statement_line_id == line.id,
            BankMatch.status == "active",
        )) or 0)
        event_used = int(db.scalar(select(
            func.coalesce(func.sum(BankMatch.amount_minor), 0)
        ).where(
            BankMatch.treasury_event_id == event.id,
            BankMatch.status == "active",
        )) or 0)
        if line_used + amount > abs(int(line.amount_minor)):
            raise BankReconciliationError("Bank line would be over-allocated.")
        if event_used + amount > abs(expected_signed):
            raise BankReconciliationError("Treasury event would be over-allocated.")
        active_pair = db.scalar(select(BankMatch.id).where(
            BankMatch.bank_statement_line_id == line.id,
            BankMatch.treasury_event_id == event.id,
            BankMatch.status == "active",
        ))
        if active_pair is not None:
            raise BankReconciliationError("This bank line and treasury event already have an active match.")
        match = BankMatch(
            bank_statement_line_id=line.id,
            treasury_event_id=event.id,
            journal_line_id=bank_journal_line.id,
            amount_minor=amount,
            status="active",
            matched_at=now,
            matched_by=matched_by,
        )
        db.add(match)
        db.flush()
        if line_used + amount == abs(int(line.amount_minor)):
            line.match_status = "matched"
        else:
            line.match_status = "unmatched"
        db.add(AuditEvent(
            organization_id=statement.organization_id,
            actor_user_id=matched_by,
            event_code="finance.bank_statement.allocation_matched",
            entity_type="bank_match",
            entity_id=match.id,
            details={
                "line_id": line.id,
                "treasury_event_id": event.id,
                "amount_minor": amount,
                "journal_entry_id": journal.id,
            },
        ))
        return match.id


def reverse_bank_match_allocation(
    *,
    match_id: str,
    reason: str,
    actor_user_id: str | None = None,
) -> str:
    explanation = reason.strip()
    if not explanation:
        raise BankReconciliationError("A reason is required to reverse a bank match.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        match = db.scalar(
            select(BankMatch).where(BankMatch.id == match_id).with_for_update()
        )
        if match is None or match.status != "active":
            raise BankReconciliationError("Only an active bank match can be reversed.")
        line = db.scalar(
            select(BankStatementLine).where(
                BankStatementLine.id == match.bank_statement_line_id
            ).with_for_update()
        )
        statement = db.scalar(
            select(BankStatement).where(
                BankStatement.id == line.statement_id
            ).with_for_update()
        ) if line is not None else None
        if statement is None or statement.status != "draft":
            raise BankReconciliationError("A finalized statement cannot be changed.")
        match.status = "reversed"
        match.reversed_at = now
        match.reversed_by = actor_user_id
        match.reversal_reason = explanation
        line_used = int(db.scalar(select(
            func.coalesce(func.sum(BankMatch.amount_minor), 0)
        ).where(
            BankMatch.bank_statement_line_id == line.id,
            BankMatch.status == "active",
        )) or 0)
        if line_used < abs(int(line.amount_minor)):
            line.match_status = "unmatched"
        db.add(AuditEvent(
            organization_id=statement.organization_id,
            actor_user_id=actor_user_id,
            event_code="finance.bank_statement.allocation_reversed",
            entity_type="bank_match",
            entity_id=match.id,
            details={"reason": explanation, "amount_minor": int(match.amount_minor)},
        ))
        return match.id


MAX_BANK_STATEMENT_FILE_BYTES = 10 * 1024 * 1024
MAX_BANK_STATEMENT_ROWS = 100_000
BANK_STATEMENT_PARSER_VERSION = "1"


def _parse_statement_date(value, default_timezone=timezone.utc) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=default_timezone)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=default_timezone)
    text = str(value or "").strip()
    if not text:
        raise BankReconciliationError("A transaction date is required in every imported row.")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.combine(date.fromisoformat(text), time.min, tzinfo=default_timezone)
        except ValueError as exc:
            raise BankReconciliationError(f"Unsupported transaction date: {text}") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=default_timezone)


def _normalize_bank_header(value: object) -> str:
    """Normalize Arabic Yeh/Kaf variants commonly found in Windows-1256 exports."""
    return str(value).strip().replace("\u064a", "\u06cc").replace("\u0643", "\u06a9")


def _read_statement_rows(
    raw_content: bytes,
    file_format: str,
    column_map: dict[str, str],
    default_currency: str,
    sheet_name: str | None = None,
    default_timezone=timezone.utc,
) -> list[dict]:
    required = {"transaction_date", "description", "amount_minor"}
    if not required.issubset(column_map):
        raise BankReconciliationError(
            "Column mapping must identify transaction_date, description and amount_minor."
        )
    if file_format == "csv":
        try:
            try:
                text_content = raw_content.decode("utf-8-sig")
            except UnicodeDecodeError:
                # Common Persian Windows exports use Windows-1256.
                text_content = raw_content.decode("cp1256")
            try:
                dialect = csv.Sniffer().sniff(text_content[:4096], delimiters=",;\t")
                if dialect.delimiter not in {",", ";", "\t"}:
                    dialect = csv.excel
            except csv.Error:
                dialect = csv.excel
            reader = csv.DictReader(StringIO(text_content), dialect=dialect)
            headers = [_normalize_bank_header(header) for header in (reader.fieldnames or [])]
            source_rows = [
                {_normalize_bank_header(key): value for key, value in row.items() if key is not None}
                for row in reader
            ]
        except (UnicodeDecodeError, csv.Error) as exc:
            raise BankReconciliationError("CSV must be valid UTF-8 or Windows-1256 text with a header row.") from exc
    elif file_format == "xlsx":
        try:
            from openpyxl import load_workbook
            workbook = load_workbook(BytesIO(raw_content), read_only=True, data_only=True)
            worksheet = workbook[sheet_name] if sheet_name else workbook.active
            iterator = worksheet.iter_rows(values_only=True)
            headers = [_normalize_bank_header(value) if value is not None else "" for value in next(iterator)]
            source_rows = [
                dict(zip(headers, row))
                for row in iterator
                if any(value is not None and str(value).strip() for value in row)
            ]
            workbook.close()
        except Exception as exc:
            raise BankReconciliationError("The XLSX file or selected worksheet could not be read.") from exc
    else:
        raise BankReconciliationError("Only CSV and XLSX bank statement files are supported.")

    if len(source_rows) > MAX_BANK_STATEMENT_ROWS:
        raise BankReconciliationError("Bank statement imports are limited to 100,000 transaction rows.")
    normalized_headers = {header: header for header in headers if header}
    column_map = {canonical: _normalize_bank_header(source_header) for canonical, source_header in column_map.items()}
    for canonical, source_header in list(column_map.items()):
        if source_header not in normalized_headers:
            if canonical in required:
                raise BankReconciliationError(f"Mapped required column was not found in the file: {source_header}")
            # Currency, value date and bank reference are optional; use their
            # documented defaults when an optional source column is absent.
            column_map.pop(canonical)
    parsed_rows = []
    for row_number, source in enumerate(source_rows, start=2):
        try:
            raw_amount = source.get(column_map["amount_minor"])
            if isinstance(raw_amount, bool) or raw_amount is None:
                raise ValueError("missing amount")
            amount_text = str(raw_amount).replace(",", "").strip()
            amount_value = int(amount_text)
            if amount_value == 0:
                raise ValueError("zero amount")
            description = str(source.get(column_map["description"]) or "").strip()
            if not description:
                raise ValueError("missing description")
            if len(description) > 500:
                raise ValueError("description exceeds 500 characters")
            currency_key = column_map.get("currency")
            currency = str(source.get(currency_key) or default_currency).strip() if currency_key else default_currency
            if not currency or len(currency) > 12:
                raise ValueError("currency must contain 1 to 12 characters")
            value_date_key = column_map.get("value_date")
            reference_key = column_map.get("bank_reference")
            bank_reference = str(source.get(reference_key)).strip() if reference_key and source.get(reference_key) not in (None, "") else None
            if bank_reference is not None and len(bank_reference) > 160:
                raise ValueError("bank reference exceeds 160 characters")
            parsed_rows.append({
                "line_number": len(parsed_rows) + 1,
                "transaction_date": _parse_statement_date(source.get(column_map["transaction_date"]), default_timezone),
                "value_date": _parse_statement_date(source.get(value_date_key), default_timezone) if value_date_key and source.get(value_date_key) not in (None, "") else None,
                "description": description,
                "amount_minor": amount_value,
                "currency": currency,
                "bank_reference": bank_reference,
            })
        except (ValueError, TypeError, BankReconciliationError) as exc:
            raise BankReconciliationError(f"Invalid bank statement row {row_number}: {exc}") from exc
    if not parsed_rows:
        raise BankReconciliationError("The imported bank statement contains no transaction rows.")
    return parsed_rows


def import_bank_statement_file(
    *,
    organization_id: str,
    ledger_account_id: str,
    statement_reference: str,
    statement_date: datetime,
    currency: str,
    opening_balance_minor: int,
    closing_balance_minor: int,
    source_filename: str,
    period_start: datetime | None = None,
    raw_content: bytes,
    column_map: dict[str, str],
    branch_id: str | None = None,
    imported_by: str | None = None,
    memo: str | None = None,
    sheet_name: str | None = None,
) -> dict:
    """Atomically store an original CSV/XLSX file and create its statement lines.

    The original bytes are retained in PostgreSQL (10 MiB limit) and keyed by
    SHA-256 per organization and bank account, making duplicate uploads idempotent.
    """
    filename = source_filename.strip()
    if not statement_reference.strip():
        raise BankReconciliationError("Statement reference is required.")
    if statement_date.tzinfo is None or statement_date.utcoffset() is None:
        raise BankReconciliationError("Statement date must include a timezone.")
    if period_start is not None and (
        period_start.tzinfo is None or period_start.utcoffset() is None or period_start > statement_date
    ):
        raise BankReconciliationError("Statement period start must be timezone-aware and no later than its end.")
    if not filename or len(filename) > 255:
        raise BankReconciliationError("A valid source filename is required.")
    if not isinstance(raw_content, (bytes, bytearray)) or not raw_content:
        raise BankReconciliationError("The uploaded bank statement file is empty.")
    raw = bytes(raw_content)
    if len(raw) > MAX_BANK_STATEMENT_FILE_BYTES:
        raise BankReconciliationError("Bank statement files are limited to 10 MiB.")
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in {"csv", "xlsx"}:
        raise BankReconciliationError("Only .csv and .xlsx files can be imported.")
    file_hash = hashlib.sha256(raw).hexdigest()
    rows = _read_statement_rows(
        raw, extension, column_map, currency, sheet_name, statement_date.tzinfo
    )
    period_start = period_start or min(row["transaction_date"] for row in rows)
    if any(not (_utc_comparable(period_start).date() <= _utc_comparable(row["transaction_date"]).date() <= _utc_comparable(statement_date).date()) for row in rows):
        raise BankReconciliationError("Imported transaction dates must fall within the stored statement period.")
    if any(row["currency"] != currency for row in rows):
        raise BankReconciliationError("Every imported row currency must match the statement currency.")
    movement_total = sum(int(row["amount_minor"]) for row in rows)
    if int(opening_balance_minor) + movement_total != int(closing_balance_minor):
        raise BankReconciliationError("Opening balance plus imported movements does not equal closing balance.")

    try:
        with session_scope() as db:
            duplicate = db.scalar(select(BankStatementImport.id).where(
                BankStatementImport.organization_id == organization_id,
                BankStatementImport.ledger_account_id == ledger_account_id,
                BankStatementImport.content_sha256 == file_hash,
            ))
            if duplicate is not None:
                raise BankReconciliationError("This exact file has already been imported for this bank account.")
            account = db.scalar(select(LedgerAccount).where(
                LedgerAccount.id == ledger_account_id,
                LedgerAccount.organization_id == organization_id,
                LedgerAccount.is_active.is_(True),
                LedgerAccount.account_type == "asset",
                LedgerAccount.currency == currency,
            ))
            if account is None:
                raise BankReconciliationError("Bank ledger account must be an active asset in the selected currency.")
            if branch_id is not None:
                branch = db.get(Branch, branch_id)
                if branch is None or branch.organization_id != organization_id:
                    raise BankReconciliationError("Statement branch must belong to the selected organization.")
            statement = BankStatement(
                organization_id=organization_id, branch_id=branch_id,
                ledger_account_id=ledger_account_id,
                statement_reference=statement_reference.strip(),
                statement_date=statement_date, period_start=period_start,
                currency=currency, opening_balance_minor=int(opening_balance_minor),
                closing_balance_minor=int(closing_balance_minor),
                status="draft", imported_by=imported_by, memo=memo,
            )
            db.add(statement)
            db.flush()
            imported = BankStatementImport(
                organization_id=organization_id, ledger_account_id=ledger_account_id,
                statement_id=statement.id, source_filename=filename,
                file_format=extension, content_sha256=file_hash,
                content_size_bytes=len(raw), raw_content=raw,
                parser_version=BANK_STATEMENT_PARSER_VERSION,
                row_count=len(rows), import_status="imported",
                imported_by=imported_by,
            )
            db.add(imported)
            for row in rows:
                db.add(BankStatementLine(statement_id=statement.id, **row, match_status="unmatched"))
            db.add(AuditEvent(
                organization_id=organization_id, actor_user_id=imported_by,
                event_code="finance.bank_statement.file_imported",
                entity_type="bank_statement_import", entity_id=imported.id,
                details={
                    "statement_id": statement.id, "filename": filename,
                    "sha256": file_hash, "row_count": len(rows),
                    "content_size_bytes": len(raw), "file_format": extension,
                },
            ))
            db.flush()
            return {"statement_id": statement.id, "import_id": imported.id,
                    "sha256": file_hash, "row_count": len(rows)}
    except IntegrityError as exc:
        raise BankReconciliationError(
            "The file or statement reference conflicts with an existing import."
        ) from exc


def confirm_bank_ledger_line_allocation(
    *,
    line_id: str,
    journal_line_id: str,
    amount_minor: int,
    matched_by: str | None = None,
) -> str:
    """Allocate a bank statement movement directly to a posted GL bank-account line."""
    amount = int(amount_minor)
    if amount <= 0:
        raise BankReconciliationError("Bank match allocation must be positive.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        line = db.scalar(select(BankStatementLine).where(
            BankStatementLine.id == line_id
        ).with_for_update())
        if line is None:
            raise BankReconciliationError("Bank statement line was not found.")
        if line.match_status == "ignored":
            raise BankReconciliationError("An ignored bank line cannot receive a match allocation.")
        if line.matched_treasury_event_id is not None:
            raise BankReconciliationError("Legacy one-to-one matching already occupies this bank line.")
        statement = db.scalar(select(BankStatement).where(
            BankStatement.id == line.statement_id
        ).with_for_update())
        if statement is None or statement.status != "draft":
            raise BankReconciliationError("Statement is not open for reconciliation.")
        journal_line = db.scalar(select(JournalLine).where(
            JournalLine.id == journal_line_id
        ).with_for_update())
        if journal_line is None:
            raise BankReconciliationError("Ledger journal line was not found.")
        entry = db.scalar(select(JournalEntry).where(
            JournalEntry.id == journal_line.journal_entry_id
        ).with_for_update())
        account = db.scalar(select(LedgerAccount).where(
            LedgerAccount.id == journal_line.account_id
        ).with_for_update())
        if entry is None or entry.organization_id != statement.organization_id or entry.status != "posted":
            raise BankReconciliationError("Only a posted journal entry in this organization can be reconciled.")
        if entry.entry_date > statement.statement_date:
            raise BankReconciliationError("A future ledger entry cannot be matched to this bank statement.")
        if account is None or account.id != statement.ledger_account_id:
            raise BankReconciliationError("Ledger line must belong to this statement's bank account.")
        if account.organization_id != statement.organization_id or account.account_type != "asset" or not account.is_active:
            raise BankReconciliationError("Ledger line account must be an active bank asset in this organization.")
        if account.currency != statement.currency or journal_line.currency != statement.currency or line.currency != statement.currency:
            raise BankReconciliationError("Statement, bank line and ledger account currencies must match.")
        signed_amount = int(journal_line.debit_minor) - int(journal_line.credit_minor)
        if signed_amount == 0:
            raise BankReconciliationError("A zero-value ledger line cannot be reconciled.")
        if (line.amount_minor > 0) != (signed_amount > 0):
            raise BankReconciliationError("Bank line direction does not agree with the ledger posting.")
        event_match = db.scalar(select(BankMatch.id).where(
            BankMatch.journal_line_id == journal_line.id,
            BankMatch.status == "active",
            BankMatch.treasury_event_id.is_not(None),
        ))
        if event_match is not None:
            raise BankReconciliationError("This ledger line is already reconciled through a treasury event.")
        line_used = int(db.scalar(select(
            func.coalesce(func.sum(BankMatch.amount_minor), 0)
        ).where(
            BankMatch.bank_statement_line_id == line.id,
            BankMatch.status == "active",
        )) or 0)
        ledger_used = int(db.scalar(select(
            func.coalesce(func.sum(BankMatch.amount_minor), 0)
        ).where(
            BankMatch.journal_line_id == journal_line.id,
            BankMatch.status == "active",
        )) or 0)
        if line_used + amount > abs(int(line.amount_minor)):
            raise BankReconciliationError("Bank line would be over-allocated.")
        if ledger_used + amount > abs(signed_amount):
            raise BankReconciliationError("Ledger journal line would be over-allocated.")
        active_pair = db.scalar(select(BankMatch.id).where(
            BankMatch.bank_statement_line_id == line.id,
            BankMatch.journal_line_id == journal_line.id,
            BankMatch.status == "active",
        ))
        if active_pair is not None:
            raise BankReconciliationError("This bank line and ledger line already have an active match.")
        match = BankMatch(
            bank_statement_line_id=line.id,
            treasury_event_id=None,
            journal_line_id=journal_line.id,
            amount_minor=amount,
            status="active",
            matched_at=now,
            matched_by=matched_by,
        )
        db.add(match)
        db.flush()
        if line_used + amount == abs(int(line.amount_minor)):
            line.match_status = "matched"
        else:
            line.match_status = "unmatched"
        db.add(AuditEvent(
            organization_id=statement.organization_id,
            actor_user_id=matched_by,
            event_code="finance.bank_statement.ledger_line_matched",
            entity_type="bank_match",
            entity_id=match.id,
            details={
                "line_id": line.id, "journal_line_id": journal_line.id,
                "journal_entry_id": entry.id, "amount_minor": amount,
            },
        ))
        return match.id


def calculate_bank_reconciliation_report(
    *,
    statement_id: str,
    period_start: datetime | None = None,
) -> dict:
    """Compare statement movements with posted GL movements and expose open items.

    Outstanding bank movements adjust the ledger side; outstanding GL movements
    adjust the bank side. The report never posts journals or settles obligations.
    """
    if period_start is not None and (period_start.tzinfo is None or period_start.utcoffset() is None):
        raise BankReconciliationError("Reconciliation period start must include a timezone.")
    with session_scope() as db:
        statement = db.get(BankStatement, statement_id)
        if statement is None:
            raise BankReconciliationError("Bank statement was not found.")
        if period_start is not None and _utc_comparable(period_start) != _utc_comparable(statement.period_start):
            raise BankReconciliationError("Use the reconciliation period start stored on the bank statement.")
        period_start = statement.period_start
        if _utc_calendar_date(period_start) > _utc_calendar_date(statement.statement_date):
            raise BankReconciliationError("Reconciliation period start cannot be after statement end.")
        account = db.scalar(select(LedgerAccount).where(
            LedgerAccount.id == statement.ledger_account_id,
            LedgerAccount.organization_id == statement.organization_id,
            LedgerAccount.account_type == "asset",
            LedgerAccount.currency == statement.currency,
        ))
        if account is None:
            raise BankReconciliationError("Statement bank account is missing or inconsistent.")

        ledger_rows = db.execute(
            select(JournalLine, JournalEntry)
            .join(JournalEntry, JournalEntry.id == JournalLine.journal_entry_id)
            .where(
                JournalLine.account_id == account.id,
                JournalLine.currency == statement.currency,
                JournalEntry.organization_id == statement.organization_id,
                JournalEntry.status == "posted",
            )
        ).all()
        ledger_by_id = {}
        ledger_opening = 0
        ledger_movement = 0
        for journal_line, entry in ledger_rows:
            signed = int(journal_line.debit_minor) - int(journal_line.credit_minor)
            ledger_by_id[journal_line.id] = {
                "line": journal_line, "entry": entry, "signed": signed,
            }
            if _utc_calendar_date(entry.entry_date) < _utc_calendar_date(period_start):
                ledger_opening += signed
            elif _utc_calendar_date(entry.entry_date) <= _utc_calendar_date(statement.statement_date):
                ledger_movement += signed

        bank_lines = list(db.scalars(select(BankStatementLine).where(
            BankStatementLine.statement_id == statement.id
        ).order_by(BankStatementLine.line_number)))
        bank_matched = {line.id: 0 for line in bank_lines}
        ledger_matched = {line_id: 0 for line_id in ledger_by_id}
        active_matches = list(db.scalars(
            select(BankMatch)
            .join(BankStatementLine, BankStatementLine.id == BankMatch.bank_statement_line_id)
            .where(
                BankStatementLine.statement_id == statement.id,
                BankMatch.status == "active",
            )
            .order_by(BankMatch.id)
        ))

        def assign_match(bank_line_id: str, journal_line_id: str, amount: int) -> None:
            bank_line = next((row for row in bank_lines if row.id == bank_line_id), None)
            ledger_item = ledger_by_id.get(journal_line_id)
            if bank_line is None or ledger_item is None:
                raise BankReconciliationError("A bank match points outside this statement or posted ledger period.")
            if not (_utc_calendar_date(period_start) <= _utc_calendar_date(ledger_item["entry"].entry_date) <= _utc_calendar_date(statement.statement_date)):
                raise BankReconciliationError("A matched ledger line falls outside the reconciliation period.")
            signed_gl = int(ledger_item["signed"])
            if amount <= 0 or signed_gl == 0:
                raise BankReconciliationError("A bank match has an invalid allocation or zero ledger line.")
            if (int(bank_line.amount_minor) > 0) != (signed_gl > 0):
                raise BankReconciliationError("Matched bank and ledger movements have opposite directions.")
            bank_matched[bank_line_id] += amount
            ledger_matched[journal_line_id] += amount

        event_allocated = {}
        event_expected = {}
        for match in active_matches:
            journal_line_id = match.journal_line_id
            if journal_line_id is None and match.treasury_event_id is not None:
                event = db.get(TreasuryCheckEvent, match.treasury_event_id)
                if event is None or event.accounting_journal_entry_id is None:
                    raise BankReconciliationError("A legacy treasury match has no accounting journal.")
                candidates = list(db.scalars(select(JournalLine).where(
                    JournalLine.journal_entry_id == event.accounting_journal_entry_id,
                    JournalLine.account_id == account.id,
                )))
                if len(candidates) != 1:
                    raise BankReconciliationError("A legacy treasury match cannot be mapped to one bank ledger line.")
                journal_line_id = candidates[0].id
            if journal_line_id is None:
                raise BankReconciliationError("An active bank match has no ledger-line target.")
            if match.treasury_event_id is not None:
                event = db.get(TreasuryCheckEvent, match.treasury_event_id)
                if event is None:
                    raise BankReconciliationError("A bank match references a missing treasury event.")
                check = db.get(TreasuryCheck, event.check_id)
                if check is None or check.organization_id != statement.organization_id or check.currency != statement.currency:
                    raise BankReconciliationError("Treasury event ownership or currency does not match the statement.")
                expected_event_amount = _signed_event_amount(event, check)
                ledger_item = ledger_by_id.get(journal_line_id)
                if ledger_item is None or ledger_item["entry"].id != event.accounting_journal_entry_id:
                    raise BankReconciliationError("Treasury event and matched ledger line do not share a journal.")
                if int(ledger_item["signed"]) != expected_event_amount:
                    raise BankReconciliationError("Treasury event amount does not agree with its posted bank ledger line.")
                event_allocated[event.id] = event_allocated.get(event.id, 0) + int(match.amount_minor)
                event_expected[event.id] = abs(expected_event_amount)
            assign_match(match.bank_statement_line_id, journal_line_id, int(match.amount_minor))

        # Backward compatibility for one-to-one matches created before BankMatch existed.
        for bank_line in bank_lines:
            if bank_line.matched_treasury_event_id is None:
                continue
            has_allocation = any(match.bank_statement_line_id == bank_line.id for match in active_matches)
            if has_allocation:
                continue
            event = db.get(TreasuryCheckEvent, bank_line.matched_treasury_event_id)
            if event is None or event.accounting_journal_entry_id is None:
                raise BankReconciliationError("A legacy bank-line match has no accounting journal.")
            check = db.get(TreasuryCheck, event.check_id)
            if check is None or check.organization_id != statement.organization_id or check.currency != statement.currency:
                raise BankReconciliationError("Legacy treasury match ownership or currency does not match the statement.")
            expected_event_amount = _signed_event_amount(event, check)
            candidates = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == event.accounting_journal_entry_id,
                JournalLine.account_id == account.id,
            )))
            if len(candidates) != 1 or int(candidates[0].debit_minor) - int(candidates[0].credit_minor) != expected_event_amount:
                raise BankReconciliationError("A legacy bank-line match cannot be mapped to one consistent bank ledger line.")
            event_allocated[event.id] = event_allocated.get(event.id, 0) + abs(int(bank_line.amount_minor))
            event_expected[event.id] = abs(expected_event_amount)
            assign_match(bank_line.id, candidates[0].id, abs(int(bank_line.amount_minor)))
        for event_id, allocated in event_allocated.items():
            if allocated > event_expected[event_id]:
                raise BankReconciliationError("Bank allocations exceed the underlying treasury event amount.")

        unmatched_bank_items = []
        ignored_bank_items = []
        ignored_bank_movement = 0
        bank_movement = 0
        unmatched_bank_movement = 0
        for bank_line in bank_lines:
            if not (_utc_calendar_date(period_start) <= _utc_calendar_date(bank_line.transaction_date) <= _utc_calendar_date(statement.statement_date)):
                raise BankReconciliationError("A bank statement line falls outside the reconciliation period.")
            signed = int(bank_line.amount_minor)
            bank_movement += signed
            matched = bank_matched[bank_line.id]
            if matched > abs(signed):
                raise BankReconciliationError("Bank line allocations exceed the statement line amount.")
            remaining = (1 if signed > 0 else -1) * (abs(signed) - matched)
            if bank_line.match_status == "ignored":
                if not bank_line.memo or "Ignored:" not in bank_line.memo:
                    raise BankReconciliationError("Ignored bank lines must retain a documented reason.")
                ignored_bank_movement += remaining
                if remaining:
                    ignored_bank_items.append({
                        "line_id": bank_line.id, "line_number": bank_line.line_number,
                        "description": bank_line.description, "amount_minor": remaining,
                        "currency": bank_line.currency, "reason": bank_line.memo,
                    })
            else:
                unmatched_bank_movement += remaining
                if remaining:
                    unmatched_bank_items.append({
                        "line_id": bank_line.id,
                        "line_number": bank_line.line_number,
                        "description": bank_line.description,
                        "amount_minor": remaining,
                        "currency": bank_line.currency,
                        "match_status": bank_line.match_status,
                    })

        unmatched_ledger_items = []
        unmatched_ledger_movement = 0
        for journal_line_id, item in ledger_by_id.items():
            entry = item["entry"]
            if not (_utc_calendar_date(period_start) <= _utc_calendar_date(entry.entry_date) <= _utc_calendar_date(statement.statement_date)):
                continue
            signed = int(item["signed"])
            matched = ledger_matched[journal_line_id]
            if matched > abs(signed):
                raise BankReconciliationError("Bank match allocations exceed a posted ledger line.")
            remaining = (1 if signed > 0 else -1) * (abs(signed) - matched)
            unmatched_ledger_movement += remaining
            if remaining:
                unmatched_ledger_items.append({
                    "journal_line_id": journal_line_id,
                    "entry_no": entry.entry_no,
                    "entry_date": entry.entry_date.isoformat(),
                    "description": item["line"].description,
                    "amount_minor": remaining,
                    "currency": statement.currency,
                })

        bank_closing = int(statement.opening_balance_minor) + bank_movement
        if bank_closing != int(statement.closing_balance_minor):
            raise BankReconciliationError("Stored statement movements do not reconcile to its closing balance.")
        ledger_closing = ledger_opening + ledger_movement
        adjusted_bank = bank_closing + unmatched_ledger_movement
        adjusted_ledger = ledger_closing + unmatched_bank_movement
        difference = adjusted_bank - adjusted_ledger
        opening_difference = int(statement.opening_balance_minor) - ledger_opening
        fully_allocated = not unmatched_bank_items and not unmatched_ledger_items
        exception_adjusted_difference = difference - ignored_bank_movement
        if difference == 0 and opening_difference == 0 and fully_allocated and not ignored_bank_items:
            report_status = "balanced"
        elif exception_adjusted_difference == 0 and opening_difference == 0 and fully_allocated and ignored_bank_items:
            report_status = "balanced_with_exceptions"
        else:
            report_status = "open"
        return {
            "statement_id": statement.id,
            "organization_id": statement.organization_id,
            "ledger_account_id": account.id,
            "currency": statement.currency,
            "period_start": _utc_comparable(period_start).isoformat(),
            "period_end": _utc_comparable(statement.statement_date).isoformat(),
            "bank": {
                "opening_balance_minor": int(statement.opening_balance_minor),
                "movement_minor": bank_movement,
                "closing_balance_minor": bank_closing,
            },
            "ledger": {
                "opening_balance_minor": ledger_opening,
                "movement_minor": ledger_movement,
                "closing_balance_minor": ledger_closing,
            },
            "opening_balance_difference_minor": opening_difference,
            "unmatched_bank_movement_minor": unmatched_bank_movement,
            "ignored_bank_movement_minor": ignored_bank_movement,
            "exception_adjusted_difference_minor": exception_adjusted_difference,
            "unmatched_ledger_movement_minor": unmatched_ledger_movement,
            "adjusted_bank_balance_minor": adjusted_bank,
            "adjusted_ledger_balance_minor": adjusted_ledger,
            "adjusted_difference_minor": difference,
            "status": report_status,
            "unmatched_bank_items": unmatched_bank_items,
            "ignored_bank_items": ignored_bank_items,
            "unmatched_ledger_items": unmatched_ledger_items,
        }


_BANK_ADJUSTMENT_REASONS = {"bank_fee", "interest", "tax", "correction", "other"}


def _require_bank_adjustment_permission(
    organization_id: str,
    branch_id: str | None,
    actor_user_id: str | None,
    permission_code: str,
) -> None:
    if actor_user_id is None or not has_permission(
        actor_user_id, organization_id, permission_code, branch_id
    ):
        raise BankReconciliationError(f"Missing required permission: {permission_code}.")



def request_bank_reconciliation_adjustment(
    *,
    statement_id: str,
    statement_line_id: str,
    offset_account_id: str,
    amount_minor: int,
    bank_effect: str,
    reason_code: str,
    description: str,
    requested_by: str | None,
) -> str:
    """Create a pending adjustment request; no journal is posted at request time."""
    amount = int(amount_minor)
    effect = bank_effect.strip().lower()
    reason = reason_code.strip().lower()
    memo = description.strip()
    if amount <= 0 or effect not in {"increase", "decrease"}:
        raise BankReconciliationError("Adjustment amount must be positive and bank effect must be increase or decrease.")
    if reason not in _BANK_ADJUSTMENT_REASONS or not memo or len(memo) > 300:
        raise BankReconciliationError("A valid reason code and description (1–300 characters) are required.")
    with session_scope() as db:
        statement = db.scalar(select(BankStatement).where(
            BankStatement.id == statement_id
        ).with_for_update())
        if statement is None or statement.status != "draft":
            raise BankReconciliationError("Only an open draft statement can receive adjustment requests.")
        _require_bank_adjustment_permission(
            statement.organization_id, statement.branch_id,
            requested_by, "bank_adjustment.request",
        )
        line = db.scalar(select(BankStatementLine).where(
            BankStatementLine.id == statement_line_id,
            BankStatementLine.statement_id == statement.id,
        ).with_for_update())
        if line is None or line.match_status != "unmatched" or line.matched_treasury_event_id is not None:
            raise BankReconciliationError("Adjustment must reference an unmatched line in this statement.")
        expected_effect = "increase" if int(line.amount_minor) > 0 else "decrease"
        if int(line.amount_minor) == 0 or abs(int(line.amount_minor)) != amount or effect != expected_effect:
            raise BankReconciliationError("Adjustment amount and bank effect must exactly match the selected bank line.")
        if db.scalar(select(BankMatch.id).where(
            BankMatch.bank_statement_line_id == line.id,
            BankMatch.status == "active",
        )) is not None:
            raise BankReconciliationError("A partially or fully allocated bank line cannot receive an adjustment request.")
        account = db.scalar(select(LedgerAccount).where(
            LedgerAccount.id == statement.ledger_account_id,
            LedgerAccount.organization_id == statement.organization_id,
            LedgerAccount.account_type == "asset",
            LedgerAccount.is_active.is_(True),
        ).with_for_update())
        offset = db.scalar(select(LedgerAccount).where(
            LedgerAccount.id == offset_account_id,
            LedgerAccount.organization_id == statement.organization_id,
            LedgerAccount.is_active.is_(True),
        ).with_for_update())
        if account is None or offset is None or offset.id == account.id:
            raise BankReconciliationError("An active same-organization offset account distinct from the bank account is required.")
        if account.currency != statement.currency or offset.currency != statement.currency or line.currency != statement.currency:
            raise BankReconciliationError("Bank statement, bank account, offset account and line currencies must match.")
        if db.scalar(select(BankReconciliationAdjustment.id).where(
            BankReconciliationAdjustment.statement_line_id == line.id,
            BankReconciliationAdjustment.status.in_({"pending", "posted"}),
        )) is not None:
            raise BankReconciliationError("This bank line already has a pending or posted adjustment.")
        row = BankReconciliationAdjustment(
            organization_id=statement.organization_id,
            statement_id=statement.id,
            statement_line_id=line.id,
            offset_account_id=offset.id,
            amount_minor=amount,
            bank_effect=effect,
            reason_code=reason,
            description=memo,
            status="pending",
            requested_by=requested_by,
        )
        db.add(row)
        db.flush()
        db.add(AuditEvent(
            organization_id=statement.organization_id, actor_user_id=requested_by,
            event_code="finance.bank_adjustment.requested",
            entity_type="bank_reconciliation_adjustment", entity_id=row.id,
            details={"statement_id": statement.id, "statement_line_id": line.id,
                     "amount_minor": amount, "bank_effect": effect, "reason_code": reason},
        ))
        return row.id


def approve_bank_reconciliation_adjustment(
    *, adjustment_id: str, approved_by: str | None
) -> str:
    """Post a balanced bank/offset journal only after a distinct approver confirms."""
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        adjustment = db.scalar(select(BankReconciliationAdjustment).where(
            BankReconciliationAdjustment.id == adjustment_id
        ).with_for_update())
        if adjustment is None or adjustment.status != "pending":
            raise BankReconciliationError("Only a pending bank adjustment can be approved.")
        if approved_by is None or approved_by == adjustment.requested_by:
            raise BankReconciliationError("A different authenticated approver is required.")
        statement = db.scalar(select(BankStatement).where(
            BankStatement.id == adjustment.statement_id
        ).with_for_update())
        if statement is None:
            raise BankReconciliationError("Adjustment statement was not found.")
        _require_bank_adjustment_permission(
            statement.organization_id, statement.branch_id,
            approved_by, "bank_adjustment.approve",
        )
        line = db.scalar(select(BankStatementLine).where(
            BankStatementLine.id == adjustment.statement_line_id
        ).with_for_update())
        bank = db.scalar(select(LedgerAccount).where(
            LedgerAccount.id == statement.ledger_account_id,
            LedgerAccount.organization_id == adjustment.organization_id,
            LedgerAccount.account_type == "asset",
            LedgerAccount.currency == statement.currency,
            LedgerAccount.is_active.is_(True),
        ).with_for_update()) if statement else None
        offset = db.scalar(select(LedgerAccount).where(
            LedgerAccount.id == adjustment.offset_account_id,
            LedgerAccount.organization_id == adjustment.organization_id,
            LedgerAccount.currency == statement.currency if statement else "",
            LedgerAccount.is_active.is_(True),
        ).with_for_update())
        if statement is None or statement.status != "draft" or line is None or bank is None or offset is None:
            raise BankReconciliationError("Statement or adjustment accounts are no longer eligible.")
        if line.match_status != "unmatched" or abs(int(line.amount_minor)) != int(adjustment.amount_minor):
            raise BankReconciliationError("Bank line has changed or is no longer available for adjustment.")
        if (int(line.amount_minor) > 0) != (adjustment.bank_effect == "increase"):
            raise BankReconciliationError("Adjustment direction no longer agrees with the bank line.")
        if db.scalar(select(BankMatch.id).where(
            BankMatch.bank_statement_line_id == line.id,
            BankMatch.status == "active",
        )) is not None:
            raise BankReconciliationError("Bank line already has an active allocation.")
        if db.scalar(select(BankReconciliationAdjustment.id).where(
            BankReconciliationAdjustment.statement_line_id == line.id,
            BankReconciliationAdjustment.status == "posted",
        )) is not None:
            raise BankReconciliationError("A posted adjustment already exists for this bank line.")

        entry = JournalEntry(
            organization_id=adjustment.organization_id,
            branch_id=statement.branch_id,
            entry_no=f"BRA-{adjustment.id}",
            entry_date=statement.statement_date,
            description=f"Bank reconciliation: {adjustment.description}",
            status="posted", source_type="bank_reconciliation_adjustment",
            source_id=adjustment.id, posted_at=now, created_by=approved_by,
        )
        db.add(entry)
        db.flush()
        if adjustment.bank_effect == "increase":
            bank_line = JournalLine(
                journal_entry_id=entry.id, account_id=bank.id,
                description=adjustment.description, debit_minor=adjustment.amount_minor,
                credit_minor=0, currency=statement.currency,
            )
            offset_line = JournalLine(
                journal_entry_id=entry.id, account_id=offset.id,
                description=adjustment.description, debit_minor=0,
                credit_minor=adjustment.amount_minor, currency=statement.currency,
            )
        else:
            bank_line = JournalLine(
                journal_entry_id=entry.id, account_id=bank.id,
                description=adjustment.description, debit_minor=0,
                credit_minor=adjustment.amount_minor, currency=statement.currency,
            )
            offset_line = JournalLine(
                journal_entry_id=entry.id, account_id=offset.id,
                description=adjustment.description, debit_minor=adjustment.amount_minor,
                credit_minor=0, currency=statement.currency,
            )
        db.add_all([bank_line, offset_line])
        db.flush()
        match = BankMatch(
            bank_statement_line_id=line.id, treasury_event_id=None,
            journal_line_id=bank_line.id, amount_minor=adjustment.amount_minor,
            status="active", matched_at=now, matched_by=approved_by,
        )
        db.add(match)
        adjustment.status = "posted"
        adjustment.approved_by = approved_by
        adjustment.journal_entry_id = entry.id
        line.match_status = "matched"
        line.matched_at = now
        line.matched_by = approved_by
        db.add(AuditEvent(
            organization_id=adjustment.organization_id, actor_user_id=approved_by,
            event_code="finance.bank_adjustment.approved_and_posted",
            entity_type="bank_reconciliation_adjustment", entity_id=adjustment.id,
            details={"journal_entry_id": entry.id, "bank_match_id": match.id,
                     "amount_minor": adjustment.amount_minor, "currency": statement.currency},
        ))
        return entry.id


def reject_bank_reconciliation_adjustment(
    *, adjustment_id: str, rejected_by: str | None, reason: str
) -> None:
    memo = reason.strip()
    if rejected_by is None or not memo or len(memo) > 500:
        raise BankReconciliationError("An authenticated reviewer and rejection reason are required.")
    with session_scope() as db:
        row = db.scalar(select(BankReconciliationAdjustment).where(
            BankReconciliationAdjustment.id == adjustment_id
        ).with_for_update())
        if row is None or row.status != "pending":
            raise BankReconciliationError("Only a pending adjustment can be rejected.")
        statement = db.get(BankStatement, row.statement_id)
        if statement is None:
            raise BankReconciliationError("Adjustment statement was not found.")
        _require_bank_adjustment_permission(
            statement.organization_id, statement.branch_id,
            rejected_by, "bank_adjustment.reject",
        )
        if rejected_by == row.requested_by:
            raise BankReconciliationError("A different reviewer is required to reject this adjustment.")
        row.status = "rejected"
        db.add(AuditEvent(
            organization_id=row.organization_id, actor_user_id=rejected_by,
            event_code="finance.bank_adjustment.rejected",
            entity_type="bank_reconciliation_adjustment", entity_id=row.id,
            details={"reason": memo},
        ))


def reverse_bank_reconciliation_adjustment(
    *, adjustment_id: str, reversed_by: str | None, reason: str
) -> str:
    """Post an equal and opposite journal and release the original bank-line match."""
    memo = reason.strip()
    if reversed_by is None or not memo or len(memo) > 500:
        raise BankReconciliationError("An authenticated reviewer and reversal reason are required.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        adjustment = db.scalar(select(BankReconciliationAdjustment).where(
            BankReconciliationAdjustment.id == adjustment_id
        ).with_for_update())
        if adjustment is None or adjustment.status != "posted":
            raise BankReconciliationError("Only a posted adjustment can be reversed.")
        if reversed_by is None or reversed_by == adjustment.approved_by:
            raise BankReconciliationError("A different authorized reviewer must reverse the original approver's adjustment.")
        statement = db.scalar(select(BankStatement).where(
            BankStatement.id == adjustment.statement_id
        ).with_for_update())
        if statement is None:
            raise BankReconciliationError("Adjustment statement was not found.")
        _require_bank_adjustment_permission(
            statement.organization_id, statement.branch_id,
            reversed_by, "bank_adjustment.reverse",
        )
        line = db.scalar(select(BankStatementLine).where(
            BankStatementLine.id == adjustment.statement_line_id
        ).with_for_update())
        if statement is None or statement.status != "draft" or line is None:
            raise BankReconciliationError("Only an open draft statement can reverse its adjustment.")
        original = db.get(JournalEntry, adjustment.journal_entry_id)
        if original is None or original.status != "posted":
            raise BankReconciliationError("Original adjustment journal is missing or not posted.")
        original_lines = list(db.scalars(select(JournalLine).where(
            JournalLine.journal_entry_id == original.id
        )))
        reversal = JournalEntry(
            organization_id=adjustment.organization_id,
            branch_id=statement.branch_id,
            entry_no=f"BRAR-{adjustment.id}",
            entry_date=statement.statement_date,
            description=f"Reversal of bank reconciliation: {memo}",
            status="posted", source_type="bank_reconciliation_adjustment_reversal",
            source_id=adjustment.id, posted_at=now, created_by=reversed_by,
        )
        db.add(reversal)
        db.flush()
        reversed_lines = []
        for original_line in original_lines:
            reversed_lines.append(JournalLine(
                journal_entry_id=reversal.id, account_id=original_line.account_id,
                description=f"Reversal: {memo}",
                debit_minor=int(original_line.credit_minor),
                credit_minor=int(original_line.debit_minor),
                currency=original_line.currency,
            ))
        db.add_all(reversed_lines)
        db.flush()
        matches = list(db.scalars(select(BankMatch).where(
            BankMatch.bank_statement_line_id == line.id,
            BankMatch.journal_line_id.in_([row.id for row in original_lines]),
            BankMatch.status == "active",
        ).with_for_update()))
        if len(matches) != 1 or sum(int(row.amount_minor) for row in matches) != int(adjustment.amount_minor):
            raise BankReconciliationError("Original bank adjustment allocation is missing or inconsistent.")
        match = matches[0]
        match.status = "reversed"
        match.reversed_at = now
        match.reversed_by = reversed_by
        match.reversal_reason = memo
        line.match_status = "unmatched"
        line.matched_at = None
        line.matched_by = None
        adjustment.status = "reversed"
        adjustment.reversal_journal_entry_id = reversal.id
        adjustment.reversed_by = reversed_by
        adjustment.reversed_at = now
        db.add(AuditEvent(
            organization_id=adjustment.organization_id, actor_user_id=reversed_by,
            event_code="finance.bank_adjustment.reversed",
            entity_type="bank_reconciliation_adjustment", entity_id=adjustment.id,
            details={"reversal_journal_entry_id": reversal.id, "reason": memo},
        ))
        return reversal.id
