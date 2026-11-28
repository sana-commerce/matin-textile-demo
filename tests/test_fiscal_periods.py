import unittest
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

# Importing db registers the shared before_flush journal-period guard.
import sana_core.db  # noqa: F401
from sana_core.fiscal_periods import FiscalPeriodError, _period_close_snapshot
from sana_core.models import (
    Base, Currency, ExchangeRate, FiscalCalendar, FiscalPeriod, JournalEntry,
    JournalLine, LedgerAccount, Organization, OrganizationCurrency,
    OrganizationFinancialSettings,
)


class FiscalPeriodResolutionTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as db:
            organization = Organization(
                code="FISCAL-FA",
                legal_name="Fiscal Period Test",
                display_name="Fiscal Period Test",
                default_locale="fa-IR",
            )
            db.add(organization)
            db.flush()
            self.organization_id = organization.id
            db.commit()

    def tearDown(self):
        self.engine.dispose()

    def test_posted_journal_gets_jalali_month_period_automatically(self):
        effective_at = datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
        with Session(self.engine) as db:
            entry = JournalEntry(
                organization_id=self.organization_id,
                entry_no="FISCAL-POST-001",
                entry_date=effective_at,
                description="Test posted entry",
                status="posted",
            )
            db.add(entry)
            db.flush()
            self.assertIsNotNone(entry.fiscal_period_id)
            period = db.get(FiscalPeriod, entry.fiscal_period_id)
            calendar = db.get(FiscalCalendar, period.calendar_id)
            self.assertEqual(calendar.calendar_type, "jalali")
            self.assertEqual(calendar.timezone_name, "Asia/Tehran")
            self.assertEqual(period.period_type, "monthly")
            self.assertEqual(period.status, "open")
            self.assertLessEqual(period.start_date, datetime(2026, 11, 28).date())
            self.assertGreaterEqual(period.end_date, datetime(2026, 11, 28).date())
            db.commit()

    def test_closed_period_blocks_posting_but_allows_draft_assignment(self):
        effective_at = datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
        with Session(self.engine) as db:
            first = JournalEntry(
                organization_id=self.organization_id,
                entry_no="FISCAL-POST-002",
                entry_date=effective_at,
                description="Seed period",
                status="posted",
            )
            db.add(first)
            db.flush()
            period_id = first.fiscal_period_id
            period = db.get(FiscalPeriod, period_id)
            period.status = "closed"
            db.commit()

        with Session(self.engine) as db:
            draft = JournalEntry(
                organization_id=self.organization_id,
                entry_no="FISCAL-DRAFT-001",
                entry_date=effective_at,
                description="Draft in a closed period",
                status="draft",
            )
            db.add(draft)
            db.flush()
            self.assertEqual(draft.fiscal_period_id, period_id)
            db.commit()

        with Session(self.engine) as db:
            blocked = JournalEntry(
                organization_id=self.organization_id,
                entry_no="FISCAL-POST-003",
                entry_date=effective_at,
                description="Must not post in a closed period",
                status="posted",
            )
            db.add(blocked)
            with self.assertRaises(FiscalPeriodError):
                db.flush()
            db.rollback()
            self.assertIsNone(db.scalar(select(JournalEntry.id).where(
                JournalEntry.entry_no == "FISCAL-POST-003"
            )))

    def test_draft_cannot_be_promoted_after_its_period_closes(self):
        effective_at = datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
        with Session(self.engine) as db:
            draft = JournalEntry(
                organization_id=self.organization_id,
                entry_no="FISCAL-DRAFT-002",
                entry_date=effective_at,
                description="Draft before close",
                status="draft",
            )
            db.add(draft)
            db.flush()
            period = db.get(FiscalPeriod, draft.fiscal_period_id)
            period.status = "closed"
            db.commit()
            entry_id = draft.id

        with Session(self.engine) as db:
            draft = db.get(JournalEntry, entry_id)
            draft.status = "posted"
            with self.assertRaises(FiscalPeriodError):
                db.flush()
            db.rollback()


class FiscalPeriodSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as db:
            organization = Organization(
                code="CLOSE-BALANCE", legal_name="Close Balance Test",
                display_name="Close Balance Test", default_locale="en-US",
            )
            db.add(organization)
            db.flush()
            calendar = FiscalCalendar(
                organization_id=organization.id, code="UTC", name="UTC",
                calendar_type="gregorian", timezone_name="UTC", is_default=True,
            )
            db.add(calendar)
            db.add(Currency(code="USD", display_name="US dollar", currency_kind="iso4217", minor_unit_digits=2))
            db.add(OrganizationCurrency(organization_id=organization.id, currency_code="USD", is_enabled=True))
            db.flush()
            db.add(OrganizationFinancialSettings(
                organization_id=organization.id, base_currency_code="USD", rounding_mode="ROUND_HALF_UP",
            ))
            period = FiscalPeriod(
                organization_id=organization.id, calendar_id=calendar.id,
                period_code="2026-01", name="2026-01", title="January 2026",
                start_date=datetime(2026, 1, 1).date(), end_date=datetime(2026, 1, 31).date(),
                period_type="monthly", status="open", version=1,
            )
            db.add(period)
            prior_period = FiscalPeriod(
                organization_id=organization.id, calendar_id=calendar.id,
                period_code="2025-12", name="2025-12", title="December 2025",
                start_date=datetime(2025, 12, 1).date(), end_date=datetime(2025, 12, 31).date(),
                period_type="monthly", status="open", version=1,
            )
            db.add(prior_period)
            db.flush()
            cash = LedgerAccount(
                organization_id=organization.id, code="1000", title="Cash",
                account_type="asset", currency="USD",
            )
            equity = LedgerAccount(
                organization_id=organization.id, code="3000", title="Equity",
                account_type="equity", currency="USD",
            )
            revenue = LedgerAccount(
                organization_id=organization.id, code="4000", title="Revenue",
                account_type="revenue", currency="USD",
            )
            db.add_all([cash, equity, revenue])
            db.flush()
            opening = JournalEntry(
                organization_id=organization.id, fiscal_period_id=prior_period.id,
                entry_no="OPENING-001", entry_date=datetime(2025, 12, 31, 12, tzinfo=timezone.utc),
                description="Opening balances", status="posted",
            )
            movement = JournalEntry(
                organization_id=organization.id, fiscal_period_id=period.id,
                entry_no="MOVEMENT-001", entry_date=datetime(2026, 1, 15, 12, tzinfo=timezone.utc),
                description="January movement", status="posted",
            )
            db.add_all([opening, movement])
            db.flush()
            db.add_all([
                JournalLine(journal_entry_id=opening.id, account_id=cash.id,
                            debit_minor=10000, credit_minor=0, currency="USD"),
                JournalLine(journal_entry_id=opening.id, account_id=equity.id,
                            debit_minor=0, credit_minor=10000, currency="USD"),
                JournalLine(journal_entry_id=movement.id, account_id=cash.id,
                            debit_minor=5000, credit_minor=0, currency="USD"),
                JournalLine(journal_entry_id=movement.id, account_id=revenue.id,
                            debit_minor=0, credit_minor=5000, currency="USD"),
            ])
            db.commit()
            # Close the prior period only after its opening journal was posted.
            prior_period.status = "closed"
            prior_period.close_version = 1
            db.commit()
            self.organization_id = organization.id
            self.period_id = period.id

    def tearDown(self):
        self.engine.dispose()

    def test_foreign_currency_exposure_requires_approved_cutoff_rate(self):
        with Session(self.engine) as db:
            organization = db.get(Organization, self.organization_id)
            db.add(Currency(code="EUR", display_name="Euro", currency_kind="iso4217", minor_unit_digits=2))
            db.add(OrganizationCurrency(organization_id=organization.id, currency_code="EUR", is_enabled=True))
            db.flush()
            receivable = LedgerAccount(
                organization_id=organization.id, code="1200", title="EUR receivable",
                account_type="asset", currency="EUR",
            )
            clearing = LedgerAccount(
                organization_id=organization.id, code="3100", title="EUR clearing",
                account_type="equity", currency="EUR",
            )
            db.add_all([receivable, clearing])
            db.flush()
            entry = JournalEntry(
                organization_id=organization.id, fiscal_period_id=self.period_id,
                entry_no="EUR-EXPOSURE-001", entry_date=datetime(2026, 1, 20, 12, tzinfo=timezone.utc),
                description="Foreign currency exposure", status="posted",
            )
            db.add(entry)
            db.flush()
            db.add_all([
                JournalLine(journal_entry_id=entry.id, account_id=receivable.id,
                            debit_minor=25000, credit_minor=0, currency="EUR"),
                JournalLine(journal_entry_id=entry.id, account_id=clearing.id,
                            debit_minor=0, credit_minor=25000, currency="EUR"),
            ])
            db.commit()

            period = db.get(FiscalPeriod, self.period_id)
            checks, _ = _period_close_snapshot(db, period)
            self.assertFalse(checks["passed"])
            self.assertEqual(checks["missing_closing_exchange_rates"][0]["currency"], "EUR")

            rate = ExchangeRate(
                organization_id=organization.id, base_currency_code="EUR", quote_currency_code="USD",
                rate=Decimal("1.080000000000"),
                effective_at=datetime(2026, 1, 31, 12, tzinfo=timezone.utc),
                source_code="approved-close-test", status="approved",
                created_by=None, approved_by=None, approved_at=datetime(2026, 1, 31, 13, tzinfo=timezone.utc),
            )
            db.add(rate)
            db.commit()
            checks, rows = _period_close_snapshot(db, period)
            self.assertTrue(checks["passed"])
            self.assertEqual(checks["closing_exchange_rates"][0]["rate_id"], rate.id)
            self.assertEqual(checks["closing_exchange_rates"][0]["rate"], "1.080000000000")
            self.assertTrue(any(row["currency"] == "EUR" and row["closing_net_minor"] == 25000 for row in rows))

    def test_close_snapshot_reports_opening_period_and_cumulative_closing_balances(self):
        with Session(self.engine) as db:
            period = db.get(FiscalPeriod, self.period_id)
            checks, rows = _period_close_snapshot(db, period)
            by_account = {row["account_code"]: row for row in rows}
            self.assertTrue(checks["passed"])
            self.assertEqual(by_account["1000"]["opening_net_minor"], 10000)
            self.assertEqual(by_account["1000"]["period_debit_minor"], 5000)
            self.assertEqual(by_account["1000"]["period_credit_minor"], 0)
            self.assertEqual(by_account["1000"]["closing_net_minor"], 15000)
            self.assertEqual(by_account["4000"]["opening_net_minor"], 0)
            self.assertEqual(by_account["4000"]["closing_net_minor"], -5000)


if __name__ == "__main__":
    unittest.main()
