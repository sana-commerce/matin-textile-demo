import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

# Importing db registers the shared before_flush journal-period guard.
import sana_core.db  # noqa: F401
from sana_core.fiscal_periods import FiscalPeriodError
from sana_core.models import Base, FiscalCalendar, FiscalPeriod, JournalEntry, Organization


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


if __name__ == "__main__":
    unittest.main()
