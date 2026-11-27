import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    AuditEvent, Base, JournalEntry, JournalLine, LedgerAccount, Organization,
    Person, ThirdPartyObligation, ThirdPartyPayeeAccount, ThirdPartyPayment,
)
from sana_core.third_party_payables import (
    ThirdPartyObligationError, configure_third_party_accounting_rule,
    create_third_party_obligation, create_third_party_payee_account,
    pay_third_party_obligations, post_third_party_obligation,
    schedule_third_party_check_payment,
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
            db.add(org)
            db.flush()
            person = Person(person_type="company", display_name="External carrier")
            payable = LedgerAccount(
                organization_id=org.id, code="2200", title="Third-party payables",
                account_type="liability", currency="IRR", is_active=True,
            )
            expense = LedgerAccount(
                organization_id=org.id, code="6200", title="Transport expense",
                account_type="expense", currency="IRR", is_active=True,
            )
            cash = LedgerAccount(
                organization_id=org.id, code="1000", title="Cash",
                account_type="asset", currency="IRR", is_active=True,
            )
            bank = LedgerAccount(
                organization_id=org.id, code="1100", title="Bank",
                account_type="asset", currency="IRR", is_active=True,
            )
            db.add_all([person, payable, expense, cash, bank])
            db.flush()
            self.org_id, self.person_id = org.id, person.id
            self.payable_id, self.expense_id, self.cash_id, self.bank_id = payable.id, expense.id, cash.id, bank.id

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

    def test_partial_and_full_cash_settlement_updates_obligation_and_journal(self):
        payee_id, obligation_id = self._create_payee_and_obligation()
        configure_third_party_accounting_rule(
            organization_id=self.org_id, currency="IRR",
            accounts_payable_account_id=self.payable_id,
            expense_account_id=self.expense_id,
            cash_account_id=self.cash_id,
        )
        post_third_party_obligation(obligation_id)
        now = datetime.now(timezone.utc)
        first_payment = pay_third_party_obligations(
            organization_id=self.org_id,
            payee_account_id=payee_id,
            payment_no="TP-PAY-001",
            payment_date=now,
            method="cash",
            allocations=[{"obligation_id": obligation_id, "amount_minor": 50000}],
        )
        with db_module.session_scope() as db:
            self.assertEqual(db.get(ThirdPartyObligation, obligation_id).status, "partially_paid")
            payment = db.get(ThirdPartyPayment, first_payment)
            entry = db.get(JournalEntry, payment.accounting_journal_entry_id)
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == entry.id
            )))
            self.assertEqual(payment.amount_minor, 50000)
            self.assertEqual(entry.status, "posted")
            self.assertEqual(sum(line.debit_minor for line in lines), 50000)
            self.assertEqual(sum(line.credit_minor for line in lines), 50000)

        pay_third_party_obligations(
            organization_id=self.org_id,
            payee_account_id=payee_id,
            payment_no="TP-PAY-002",
            payment_date=now + timedelta(minutes=1),
            method="cash",
            allocations=[{"obligation_id": obligation_id, "amount_minor": 75000}],
        )
        with db_module.session_scope() as db:
            self.assertEqual(db.get(ThirdPartyObligation, obligation_id).status, "paid")
        with self.assertRaises(ThirdPartyObligationError):
            pay_third_party_obligations(
                organization_id=self.org_id,
                payee_account_id=payee_id,
                payment_no="TP-PAY-003",
                payment_date=now + timedelta(minutes=2),
                method="cash",
                allocations=[{"obligation_id": obligation_id, "amount_minor": 1}],
            )

    def test_outgoing_check_reserves_until_bank_clearance_then_settles(self):
        from sana_core.treasury import (
            create_issued_check, transition_issued_check,
        )
        payee_id, obligation_id = self._create_payee_and_obligation()
        configure_third_party_accounting_rule(
            organization_id=self.org_id, currency="IRR",
            accounts_payable_account_id=self.payable_id,
            expense_account_id=self.expense_id,
            bank_account_id=self.bank_id,
        )
        post_third_party_obligation(obligation_id)
        with db_module.session_scope() as db:
            person_id = db.get(ThirdPartyPayeeAccount, payee_id).person_id
        check_id = create_issued_check(
            organization_id=self.org_id,
            check_number="TP-CHECK-001",
            amount_minor=125000,
            due_date=datetime.now(timezone.utc) + timedelta(days=5),
            issued_to_person_id=person_id,
            currency="IRR",
        )
        payment_id = schedule_third_party_check_payment(
            organization_id=self.org_id,
            payee_account_id=payee_id,
            payment_no="TP-CHECK-PAY-001",
            check_id=check_id,
            allocations=[{"obligation_id": obligation_id, "amount_minor": 125000}],
        )
        with db_module.session_scope() as db:
            self.assertEqual(db.get(ThirdPartyObligation, obligation_id).status, "posted")
            self.assertEqual(db.get(ThirdPartyPayment, payment_id).status, "pending_clear")
        transition_issued_check(check_id=check_id, action="issue")
        transition_issued_check(check_id=check_id, action="present")
        transition_issued_check(check_id=check_id, action="clear")
        with db_module.session_scope() as db:
            obligation = db.get(ThirdPartyObligation, obligation_id)
            payment = db.get(ThirdPartyPayment, payment_id)
            entry = db.get(JournalEntry, payment.accounting_journal_entry_id)
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == entry.id
            )))
            self.assertEqual(obligation.status, "paid")
            self.assertEqual(payment.status, "posted")
            self.assertEqual(entry.source_type, "third_party_check_clearance")
            self.assertEqual(sum(line.debit_minor for line in lines), 125000)
            self.assertEqual(sum(line.credit_minor for line in lines), 125000)

    def test_bounced_outgoing_check_releases_obligation_reservation(self):
        from sana_core.treasury import create_issued_check, transition_issued_check
        payee_id, obligation_id = self._create_payee_and_obligation()
        configure_third_party_accounting_rule(
            organization_id=self.org_id, currency="IRR",
            accounts_payable_account_id=self.payable_id,
            expense_account_id=self.expense_id,
            cash_account_id=self.cash_id,
        )
        post_third_party_obligation(obligation_id)
        with db_module.session_scope() as db:
            person_id = db.get(ThirdPartyPayeeAccount, payee_id).person_id
        check_id = create_issued_check(
            organization_id=self.org_id,
            check_number="TP-CHECK-BOUNCE",
            amount_minor=125000,
            due_date=datetime.now(timezone.utc) + timedelta(days=5),
            issued_to_person_id=person_id,
            currency="IRR",
        )
        schedule_third_party_check_payment(
            organization_id=self.org_id,
            payee_account_id=payee_id,
            payment_no="TP-CHECK-BOUNCE-PAY",
            check_id=check_id,
            allocations=[{"obligation_id": obligation_id, "amount_minor": 125000}],
        )
        transition_issued_check(check_id=check_id, action="issue")
        transition_issued_check(check_id=check_id, action="present")
        transition_issued_check(check_id=check_id, action="bounce")
        with db_module.session_scope() as db:
            self.assertEqual(db.get(ThirdPartyObligation, obligation_id).status, "posted")
        cash_payment_id = pay_third_party_obligations(
            organization_id=self.org_id,
            payee_account_id=payee_id,
            payment_no="TP-AFTER-BOUNCE",
            payment_date=datetime.now(timezone.utc),
            method="cash",
            allocations=[{"obligation_id": obligation_id, "amount_minor": 125000}],
        )
        with db_module.session_scope() as db:
            self.assertEqual(db.get(ThirdPartyObligation, obligation_id).status, "paid")
            self.assertEqual(db.get(ThirdPartyPayment, cash_payment_id).status, "posted")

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
