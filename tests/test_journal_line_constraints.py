import unittest

# Register the shared journal fiscal-period assignment guard.
import sana_core.db  # noqa: F401
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sana_core.models import Base, JournalEntry, JournalLine, LedgerAccount, Organization


class JournalLineDatabaseConstraintTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as db:
            org = Organization(
                code="JLINE-TEST",
                legal_name="Journal Line Test",
                display_name="Journal Line Test",
            )
            db.add(org)
            db.flush()
            account = LedgerAccount(
                organization_id=org.id,
                code="1000",
                title="Cash",
                account_type="asset",
                currency="IRR",
                is_active=True,
            )
            entry = JournalEntry(
                organization_id=org.id,
                entry_no="JLINE-001",
                entry_date=datetime.now(timezone.utc),
                description="Constraint test",
                status="draft",
            )
            db.add_all([account, entry])
            db.flush()
            self.account_id = account.id
            self.entry_id = entry.id
            db.commit()

    def tearDown(self):
        self.engine.dispose()

    def assert_line_rejected(self, debit, credit):
        with Session(self.engine) as db:
            db.add(JournalLine(
                journal_entry_id=self.entry_id,
                account_id=self.account_id,
                debit_minor=debit,
                credit_minor=credit,
                currency="IRR",
            ))
            with self.assertRaises(IntegrityError):
                db.flush()
            db.rollback()

    def test_zero_value_line_is_rejected_by_database(self):
        self.assert_line_rejected(0, 0)

    def test_negative_debit_is_rejected_by_database(self):
        self.assert_line_rejected(-1, 0)

    def test_negative_credit_is_rejected_by_database(self):
        self.assert_line_rejected(0, -1)

    def test_debit_and_credit_on_same_line_are_rejected_by_database(self):
        self.assert_line_rejected(100, 100)

    def test_single_positive_side_is_accepted_by_database(self):
        with Session(self.engine) as db:
            db.add(JournalLine(
                journal_entry_id=self.entry_id,
                account_id=self.account_id,
                debit_minor=100,
                credit_minor=0,
                currency="IRR",
            ))
            db.commit()


if __name__ == "__main__":
    unittest.main()
