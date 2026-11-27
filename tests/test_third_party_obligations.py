import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    AuditEvent, Base, JournalEntry, JournalLine, LedgerAccount, Organization,
    Person, ThirdPartyObligation, ThirdPartyPayeeAccount,
)
from sana_core.third_party_payables import (
    ThirdPartyObligationError, configure_third_party_accounting_rule,
    create_third_party_obligation, create_third_party_payee_account,
    post_third_party_obligation,
)


class ThirdPartyObligationTests(unittest.TestCase):
    def setUp(self):
        self.old_engine, self.old_factory = db_module._engine, db_module._factory
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        db_module._engine = self.engine
        db_module._factory = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False,
        )
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(
                code="TP-TEST", legal_name="Third Party Test", display_name="Third Party Test",
            )
            person = Person(person_type="company", display_name="External carrier")
            payable = LedgerAccount(
                organization_id=org.id, code="2200", title="Third-party payables",
                account_type="liability", currency="IRR", is_active=True,
            )
            expense = LedgerAccount(
                organization_id=org.id, code="6200", title="Transport expense",
                account_type="expense", currency="IRR", is_active=True,
            )
            db.add(org)
            db.flush()
            person = Person(person_type="company", display_name="External carrier")
            payable.organization_id = org.id
            expense.organization_id = org.id
            db.add_all([person, payable, expense])
            db.flush()
            self.org_id, self.person_id = org.id, person.id
            self.payable_id, self.expense_id = payable.id, expense.id

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine, db_module._factory = self.old_engine, self.old_factory

    def _create_payee_and_obligation(self):
        payee_id = create_third_party_payee_account(
            organization_id=self.org_id, person_id=self.person_id,
            account_code="CARRIER-01",
        )
        now = datetime.now(timezone.utc)
        obligation_id = create_third_party_obligation(
            organization_id=self.org_id,
            payee_account_id=payee_id,
            obligation_no="TP-OBL-001",
            description="Freight and delivery service",
            issue_date=now,
            due_date=now + timedelta(days=15),
            currency="IRR",
            total_minor=125000,
            source_type="shipment",
            source_id="SHIP-001",
        )
        return payee_id, obligation_id

    def test_standalone_obligation_posts_balanced_journal_and_is_idempotent(self):
        _, obligation_id = self._create_payee_and_obligation()
        configure_third_party_accounting_rule(
            organization_id=self.org_id, currency="IRR",
            accounts_payable_account_id=self.payable_id,
            expense_account_id=self.expense_id,
        )
        journal_id = post_third_party_obligation(obligation_id)
        self.assertEqual(post_third_party_obligation(obligation_id), journal_id)
        with db_module.session_scope() as db:
            obligation = db.get(ThirdPartyObligation, obligation_id)
            entry = db.get(JournalEntry, journal_id)
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == journal_id
            )))
            self.assertEqual(obligation.status, "posted")
            self.assertEqual(obligation.accounting_journal_entry_id, journal_id)
            self.assertEqual(entry.status, "posted")
            self.assertEqual(entry.source_type, "third_party_obligation")
            self.assertEqual(sum(line.debit_minor for line in lines), 125000)
            self.assertEqual(sum(line.credit_minor for line in lines), 125000)
            self.assertEqual(len(lines), 2)
            self.assertEqual(
                db.query(AuditEvent).filter_by(
                    entity_type="third_party_obligation",
                    entity_id=obligation_id,
                    event_code="finance.third_party_obligation.posted",
                ).count(),
                1,
            )

    def test_payee_relationship_is_organization_scoped(self):
        with db_module.session_scope() as db:
            other_org = Organization(
                code="TP-OTHER", legal_name="Other", display_name="Other",
            )
            db.add(other_org)
            db.flush()
            other_org_id = other_org.id
        foreign_payee_id = create_third_party_payee_account(
            organization_id=other_org_id, person_id=self.person_id,
            account_code="OTHER-CARRIER",
        )
        now = datetime.now(timezone.utc)
        with self.assertRaises(ThirdPartyObligationError):
            create_third_party_obligation(
                organization_id=self.org_id,
                payee_account_id=foreign_payee_id,
                obligation_no="TP-OBL-FOREIGN",
                description="Must not cross organization boundary",
                issue_date=now,
                due_date=now + timedelta(days=1),
                currency="IRR",
                total_minor=1000,
            )

    def test_posting_requires_currency_specific_accounting_rule(self):
        _, obligation_id = self._create_payee_and_obligation()
        with self.assertRaises(ThirdPartyObligationError):
            post_third_party_obligation(obligation_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.get(ThirdPartyObligation, obligation_id).status, "draft")


if __name__ == "__main__":
    unittest.main()
