"""Read-only reconciliation of foreign-currency open items to GL control accounts.

The service deliberately refuses historical reconstruction when later activity
has already changed the current open-item balances. It never posts adjustments.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable, Iterable, Optional
from uuid import UUID


class FXControlReconciliationError(ValueError):
    """The requested ledger/period cannot be reconciled safely."""


@dataclass(frozen=True)
class CurrencyBalanceCheck:
    direction: str
    currency: str
    open_item_minor: int
    control_account_minor: int
    difference_minor: int


@dataclass(frozen=True)
class BaseBalanceCheck:
    direction: str
    base_currency: str
    open_item_carrying_minor: int
    control_account_base_minor: int
    difference_minor: int


@dataclass(frozen=True)
class FXControlReconciliationReport:
    ledger_id: UUID
    fiscal_period_id: UUID
    as_of_date: date
    base_currency: str
    currency_checks: tuple[CurrencyBalanceCheck, ...]
    base_checks: tuple[BaseBalanceCheck, ...]
    missing_mappings: tuple[str, ...]
    missing_base_snapshots: int
    later_activity_blockers: tuple[str, ...]
    passed: bool


def _normal_balance(direction: str, debit_minor: int, credit_minor: int) -> int:
    if direction == "receivable":
        return debit_minor - credit_minor
    if direction in ("payable", "customer_advance"):
        return credit_minor - debit_minor
    raise FXControlReconciliationError("Unknown obligation direction.")


def build_fx_control_reconciliation(
    *,
    ledger_id: UUID,
    fiscal_period_id: UUID,
    as_of_date: date,
    base_currency: str,
    obligation_rows: Iterable[tuple[str, str, int, Optional[int], int]],
    ledger_rows: Iterable[tuple[str, str, int, int]],
    missing_mappings: Iterable[str] = (),
    later_activity_blockers: Iterable[str] = (),
) -> FXControlReconciliationReport:
    """Build a deterministic report from grouped subledger and GL query rows.

    obligation_rows: (direction, currency, open_minor, open_base_minor, count)
    ledger_rows: (direction, currency, debit_minus_credit_minor, base_debit_minus_credit_minor)
    """
    if not isinstance(as_of_date, date):
        raise FXControlReconciliationError("A valid reconciliation date is required.")
    base = str(base_currency).strip().upper()
    if len(base) != 3:
        raise FXControlReconciliationError("Ledger base currency must be a three-letter code.")

    obligations: dict[tuple[str, str], int] = {}
    base_obligations = {"receivable": 0, "payable": 0, "customer_advance": 0}
    missing_snapshots = 0
    for direction, currency, open_minor, open_base_minor, count in obligation_rows:
        direction = str(direction)
        currency = str(currency).strip().upper()
        if direction not in ("receivable", "payable", "customer_advance") or len(currency) != 3:
            raise FXControlReconciliationError("Invalid obligation direction or currency.")
        key = (direction, currency)
        obligations[key] = obligations.get(key, 0) + int(open_minor)
        if open_base_minor is None:
            missing_snapshots += int(count)
        else:
            base_obligations[direction] += int(open_base_minor)

    ledger_currency: dict[tuple[str, str], int] = {}
    ledger_base = {"receivable": 0, "payable": 0, "customer_advance": 0}
    for direction, currency, debit_minus_credit, base_debit_minus_credit in ledger_rows:
        direction = str(direction)
        currency = str(currency).strip().upper()
        if direction not in ("receivable", "payable", "customer_advance") or len(currency) != 3:
            raise FXControlReconciliationError("Invalid control-account direction or currency.")
        signed = int(debit_minus_credit)
        normalized = signed if direction == "receivable" else -signed
        key = (direction, currency)
        ledger_currency[key] = ledger_currency.get(key, 0) + normalized
        base_signed = int(base_debit_minus_credit)
        ledger_base[direction] += base_signed if direction == "receivable" else -base_signed

    currency_checks = []
    for direction, currency in sorted(set(obligations) | set(ledger_currency)):
        open_minor = obligations.get((direction, currency), 0)
        gl_minor = ledger_currency.get((direction, currency), 0)
        currency_checks.append(CurrencyBalanceCheck(
            direction, currency, open_minor, gl_minor, gl_minor - open_minor,
        ))

    base_checks = tuple(
        BaseBalanceCheck(
            direction, base, base_obligations[direction], ledger_base[direction],
            ledger_base[direction] - base_obligations[direction],
        )
        for direction in ("receivable", "payable", "customer_advance")
    )
    missing = tuple(sorted(set(missing_mappings)))
    later = tuple(sorted(set(later_activity_blockers)))
    passed = (
        not missing and missing_snapshots == 0 and not later
        and all(row.difference_minor == 0 for row in currency_checks)
        and all(row.difference_minor == 0 for row in base_checks)
    )
    return FXControlReconciliationReport(
        ledger_id, fiscal_period_id, as_of_date, base, tuple(currency_checks),
        base_checks, missing, missing_snapshots, later, passed,
    )


class FXControlReconciliationService:
    """Compare open AR/AP obligations and customer advances with their GL control accounts."""

    REQUIRED_MAPPINGS = {
        "receivable": "accounts_receivable",
        "payable": "accounts_payable",
        "customer_advance": "customer_advances",
    }

    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    def reconcile(self, *, ledger_id: UUID, fiscal_period_id: UUID,
                  as_of_date: date, connection=None) -> FXControlReconciliationReport:
        if not isinstance(as_of_date, date):
            raise FXControlReconciliationError("A valid reconciliation date is required.")
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT base_currency,status FROM sana_ledger WHERE id=%s",
                (str(ledger_id),),
            )
            ledger = cur.fetchone()
            if ledger is None or ledger[1] != "open":
                raise FXControlReconciliationError("An open ledger is required.")
            base_currency = str(ledger[0]).strip().upper()

            cur.execute(
                """SELECT ledger_id,starts_on,ends_on,status
                   FROM sana_fiscal_period WHERE id=%s""",
                (str(fiscal_period_id),),
            )
            period = cur.fetchone()
            if (period is None or str(period[0]) != str(ledger_id)
                    or period[1] > as_of_date or period[2] < as_of_date
                    or period[3] != "open"):
                raise FXControlReconciliationError(
                    "An open fiscal period belonging to the ledger and covering the date is required."
                )

            cur.execute(
                """SELECT mapping_code,account_id FROM sana_ledger_account_mapping
                   WHERE ledger_id=%s AND mapping_code=ANY(%s)""",
                (str(ledger_id), list(self.REQUIRED_MAPPINGS.values())),
            )
            mappings = {row[0]: str(row[1]) for row in cur.fetchall()}
            missing_mappings = [
                code for code in self.REQUIRED_MAPPINGS.values() if code not in mappings
            ]
            if missing_mappings:
                report = build_fx_control_reconciliation(
                    ledger_id=ledger_id, fiscal_period_id=fiscal_period_id,
                    as_of_date=as_of_date, base_currency=base_currency,
                    obligation_rows=(), ledger_rows=(), missing_mappings=missing_mappings,
                )
                if owns_connection:
                    conn.commit()
                return report

            account_ids = [mappings[code] for code in self.REQUIRED_MAPPINGS.values()]
            cur.execute(
                """SELECT direction,currency,
                          COALESCE(SUM(amount_minor-settled_minor),0),
                          CASE WHEN COUNT(*) FILTER (WHERE open_base_carrying_minor IS NULL)>0
                               THEN NULL ELSE COALESCE(SUM(open_base_carrying_minor),0) END,
                          COUNT(*)
                   FROM sana_obligation
                   WHERE ledger_id=%s AND issue_date<=%s
                     AND status IN ('open','partially_settled')
                     AND amount_minor>settled_minor
                   GROUP BY direction,currency ORDER BY direction,currency""",
                (str(ledger_id), as_of_date),
            )
            obligation_rows = list(cur.fetchall())
            # Customer advances are liability open items: receipts less applications plus reversals.
            cur.execute(
                """SELECT 'customer_advance',ca.currency,
                          SUM(ca.amount_minor-COALESCE(app.applied_minor,0)+COALESCE(rev.reversed_minor,0)),
                          SUM(ca.amount_base_minor-COALESCE(app.applied_base_minor,0)+COALESCE(rev.reversed_base_minor,0)),
                          COUNT(*)
                   FROM sana_customer_advance ca
                   LEFT JOIN LATERAL (
                     SELECT SUM(x.amount_minor) AS applied_minor,
                            SUM(x.base_amount_minor) AS applied_base_minor
                     FROM (
                       SELECT amount_minor,base_amount_minor
                         FROM sana_customer_advance_application WHERE advance_id=ca.id
                       UNION ALL
                       SELECT amount_minor,advance_base_released_minor AS base_amount_minor
                         FROM sana_customer_advance_fx_application WHERE advance_id=ca.id
                     ) x
                   ) app ON true
                   LEFT JOIN LATERAL (
                     SELECT SUM(x.amount_minor) AS reversed_minor,
                            SUM(x.base_amount_minor) AS reversed_base_minor
                     FROM (
                       SELECT amount_minor,base_amount_minor
                         FROM sana_customer_advance_application_reversal WHERE advance_id=ca.id
                       UNION ALL
                       SELECT amount_minor,advance_base_released_minor AS base_amount_minor
                         FROM sana_customer_advance_fx_application_reversal WHERE advance_id=ca.id
                     ) x
                   ) rev ON true
                   WHERE ca.ledger_id=%s AND ca.effective_date<=%s
                   GROUP BY ca.currency ORDER BY ca.currency""",
                (str(ledger_id), as_of_date),
            )
            obligation_rows.extend(cur.fetchall())

            ledger_rows = []
            for direction, mapping_code in self.REQUIRED_MAPPINGS.items():
                account_id = mappings[mapping_code]
                cur.execute(
                    """SELECT jl.currency,
                              COALESCE(SUM(CASE WHEN j.source_type NOT IN ('fx_revaluation','fx_revaluation_reversal')
                                               THEN jl.debit_minor-jl.credit_minor ELSE 0 END),0),
                              COALESCE(SUM(jl.base_debit_minor-jl.base_credit_minor),0)
                       FROM sana_journal_line jl
                       JOIN sana_journal j ON j.id=jl.journal_id
                       WHERE j.ledger_id=%s AND j.status='posted'
                         AND j.journal_date<=%s AND jl.account_id=%s
                       GROUP BY jl.currency ORDER BY jl.currency""",
                    (str(ledger_id), as_of_date, account_id),
                )
                ledger_rows.extend(
                    (direction, row[0].strip(), int(row[1]), int(row[2]))
                    for row in cur.fetchall()
                )

            blockers = []
            cur.execute(
                """SELECT COUNT(*) FROM sana_journal j
                   JOIN sana_journal_line jl ON jl.journal_id=j.id
                   WHERE j.ledger_id=%s AND j.status='posted'
                     AND j.journal_date>%s AND jl.account_id=ANY(%s)""",
                (str(ledger_id), as_of_date, account_ids),
            )
            if int(cur.fetchone()[0]):
                blockers.append("posted_control_account_activity_after_cutoff")
            cur.execute(
                """SELECT COUNT(*) FROM sana_settlement_allocation sa
                   JOIN sana_cash_transaction ct ON ct.id=sa.cash_transaction_id
                   WHERE sa.ledger_id=%s AND ct.effective_date>%s""",
                (str(ledger_id), as_of_date),
            )
            if int(cur.fetchone()[0]):
                blockers.append("settlement_activity_after_cutoff")
            cur.execute(
                """SELECT COUNT(*) FROM sana_fx_revaluation_run
                   WHERE ledger_id=%s AND as_of_date>%s""",
                (str(ledger_id), as_of_date),
            )
            if int(cur.fetchone()[0]):
                blockers.append("fx_revaluation_after_cutoff")
            cur.execute(
                """SELECT
                     (SELECT COUNT(*) FROM sana_customer_advance
                       WHERE ledger_id=%s AND effective_date>%s)
                     +
                     (SELECT COUNT(*) FROM sana_customer_advance_application
                       WHERE ledger_id=%s AND effective_date>%s)
                     +
                     (SELECT COUNT(*) FROM sana_customer_advance_application_reversal
                       WHERE ledger_id=%s AND effective_date>%s)
                     +
                     (SELECT COUNT(*) FROM sana_customer_advance_fx_application
                       WHERE ledger_id=%s AND effective_date>%s)
                     +
                     (SELECT COUNT(*) FROM sana_customer_advance_fx_application_reversal
                       WHERE ledger_id=%s AND effective_date>%s)""",
                (str(ledger_id),as_of_date,str(ledger_id),as_of_date,
                 str(ledger_id),as_of_date,str(ledger_id),as_of_date,
                 str(ledger_id),as_of_date),
            )
            if int(cur.fetchone()[0]):
                blockers.append("customer_advance_activity_after_cutoff")

            report = build_fx_control_reconciliation(
                ledger_id=ledger_id, fiscal_period_id=fiscal_period_id,
                as_of_date=as_of_date, base_currency=base_currency,
                obligation_rows=obligation_rows, ledger_rows=ledger_rows,
                later_activity_blockers=blockers,
            )
            if owns_connection:
                conn.commit()
            return report
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()



@dataclass(frozen=True)
class FXDiscrepancy:
    code: str
    category: str
    severity: str
    direction: Optional[str]
    currency: Optional[str]
    expected_minor: Optional[int]
    actual_minor: Optional[int]
    difference_minor: Optional[int]
    message: str
    recommended_action: str


@dataclass(frozen=True)
class FXDiscrepancyReport:
    ledger_id: UUID
    fiscal_period_id: UUID
    as_of_date: date
    base_currency: str
    passed: bool
    discrepancy_count: int
    discrepancies: tuple[FXDiscrepancy, ...]


_LATER_ACTIVITY_LABELS = {
    "posted_control_account_activity_after_cutoff": (
        "ثبت سند در حساب کنترلی پس از تاریخ مبنا",
        "گردش‌های بعد از تاریخ مبنا را بررسی کنید و گزارش را برای تاریخ معتبر دوباره تهیه کنید.",
    ),
    "settlement_activity_after_cutoff": (
        "تسویه پس از تاریخ مبنا",
        "تاریخ تسویه‌ها و مانده اقلام باز را بررسی کنید؛ بازسازی تاریخی بدون جزئیات کافی مجاز نیست.",
    ),
    "fx_revaluation_after_cutoff": (
        "اجرای تسعیر پس از تاریخ مبنا",
        "اجرای تسعیر بعدی را بررسی کنید و از گزارش در تاریخ مبنای مناسب استفاده کنید.",
    ),
    "customer_advance_activity_after_cutoff": (
        "تخصیص یا برگشت پیش‌دریافت پس از تاریخ مبنا",
        "گردش تخصیص/برگشت پیش‌دریافت را بررسی کنید؛ برای تطبیق تاریخی از تاریخ مبنای معتبر استفاده کنید.",
    ),
}


def build_fx_discrepancy_report(
    report: FXControlReconciliationReport,
) -> FXDiscrepancyReport:
    """Convert aggregate reconciliation checks into actionable blocking findings.

    This report intentionally contains currency/direction aggregates, not
    private party or invoice details. Detailed drill-down is a separately
    permissioned query in the application layer.
    """
    items: list[FXDiscrepancy] = []
    for mapping in report.missing_mappings:
        items.append(FXDiscrepancy(
            "MISSING_CONTROL_ACCOUNT_MAPPING", "configuration", "blocking",
            None, None, None, None, None,
            f"نگاشت حساب کنترلی «{mapping}» برای این دفترکل تعریف نشده است.",
            "نگاشت حساب را در تنظیمات دفترکل تکمیل و سپس تطبیق را دوباره اجرا کنید.",
        ))
    if report.missing_base_snapshots:
        items.append(FXDiscrepancy(
            "MISSING_FX_CARRYING_SNAPSHOT", "data_integrity", "blocking",
            None, report.base_currency, report.missing_base_snapshots, None, None,
            f"برای {report.missing_base_snapshots} قلم ارزی، مانده مبنای تسعیر ثبت نشده است.",
            "سند/مانده افتتاحیه و سابقه نرخ ارز اقلام را اصلاح کنید؛ مقدار مبنا را دستی حدس نزنید.",
        ))
    for blocker in report.later_activity_blockers:
        label, action = _LATER_ACTIVITY_LABELS.get(
            blocker, ("فعالیت بعدی مانع بازسازی تاریخی", "گردش بعد از تاریخ مبنا را بررسی کنید.")
        )
        items.append(FXDiscrepancy(
            blocker.upper(), "historical_integrity", "blocking",
            None, None, None, None, None, label, action,
        ))
    for check in report.currency_checks:
        if check.difference_minor:
            items.append(FXDiscrepancy(
                "NATIVE_CURRENCY_CONTROL_MISMATCH", "currency_balance", "blocking",
                check.direction, check.currency, check.open_item_minor,
                check.control_account_minor, check.difference_minor,
                (f"مانده {check.currency} در حساب کنترلی با " +
                 ("پیش‌دریافت‌های مشتری" if check.direction == "customer_advance" else f"ریزاقلام {check.direction}") +
                 " برابر نیست."),
                "اسناد ثبت‌شده، تخصیص‌های تسویه و حساب کنترلی متناظر را بررسی کنید؛ اختلاف را با سند تعدیلی بی‌پشتوانه نپوشانید.",
            ))
    for check in report.base_checks:
        if check.difference_minor:
            items.append(FXDiscrepancy(
                "BASE_CARRYING_VALUE_MISMATCH", "base_currency_valuation", "blocking",
                check.direction, check.base_currency, check.open_item_carrying_minor,
                check.control_account_base_minor, check.difference_minor,
                f"ارزش دفتری پایه {check.base_currency} برای " +
                ("پیش‌دریافت‌های مشتری" if check.direction == "customer_advance" else check.direction) +
                " با حساب کنترلی برابر نیست.",
                "تسعیرهای ثبت‌شده، برگشت‌ها و مانده مبنای اقلام باز را بررسی کنید.",
            ))
    discrepancies = tuple(items)
    return FXDiscrepancyReport(
        report.ledger_id, report.fiscal_period_id, report.as_of_date,
        report.base_currency, not discrepancies, len(discrepancies), discrepancies,
    )
