import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.finance import (FinanceRuleError, allocate_received_check, configure_treasury_accounting_rule, post_treasury_event_journal, reverse_received_check_allocation)
from sana_core.models import (
    Base, BankStatement, BankStatementLine, JournalEntry, JournalLine, LedgerAccount, Organization,
    Person, SupplierAccount, SupplierBill, TreasuryCheck, TreasuryCheckAllocation,
    TreasuryCheckAllocationReversal, TreasuryCheckEvent,
)
from sana_core.treasury import (create_issued_check, receive_check, transition_issued_check, transition_received_check)
from sana_core.treasury_reports import list_check_balances, get_check_history
from sana_core.bank_reconciliation import (
    BankReconciliationError, add_bank_statement_line, confirm_bank_statement_match,
    create_bank_statement, finalize_bank_statement, suggest_bank_statement_matches,
)


class TreasuryAllocationReversalIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.previous_engine = db_module._engine
        self.previous_factory = db_module._factory
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        db_module._engine = self.engine
        db_module._factory = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False,
        )
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            organization = Organization(
                code="TEST-SANA",
                legal_name="SANA Test Organization",
                display_name="SANA Test",
            )
            person = Person(person_type="company", display_name="Test supplier")
            db.add_all([organization, person])
            db.flush()
            supplier = SupplierAccount(
                organization_id=organization.id, person_id=person.id,
                account_code="SUP-TEST", currency="IRR", is_active=True,
            )
            db.add(supplier)
            db.flush()
            now = datetime.now(timezone.utc)
            bill_one = SupplierBill(
                organization_id=organization.id, supplier_account_id=supplier.id,
                supplier_invoice_no="SUP-INV-001", invoice_date=now,
                due_date=now + timedelta(days=30), currency="IRR",
                subtotal_minor=7000, tax_minor=0, total_minor=7000, status="posted",
            )
            bill_two = SupplierBill(
                organization_id=organization.id, supplier_account_id=supplier.id,
                supplier_invoice_no="SUP-INV-002", invoice_date=now,
                due_date=now + timedelta(days=30), currency="IRR",
                subtotal_minor=7000, tax_minor=0, total_minor=7000, status="posted",
            )
            db.add_all([bill_one, bill_two])
            db.flush()
            self.bill_one_id, self.bill_two_id = bill_one.id, bill_two.id

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine = self.previous_engine
        db_module._factory = self.previous_factory

    def _allocated_bounced_check(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
        check_id = receive_check(
            organization_id=organization_id,
            check_number="TEST-001",
            amount_minor=10000,
            due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        allocation_id = allocate_received_check(
            check_id, "supplier_bill", self.bill_one_id, 7000,
        )
        transition_received_check(check_id=check_id, action="deposit")
        transition_received_check(check_id=check_id, action="bounce")
        return organization_id, check_id, allocation_id

    def test_unknown_and_legacy_target_types_are_rejected_without_writing(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
        check_id = receive_check(
            organization_id=organization_id, check_number="TEST-UNKNOWN",
            amount_minor=5000, due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        for target_type, target_id in [
            ("supplier_payable", self.bill_one_id),
            ("third_party_obligation", "future-obligation-id"),
            ("sales_invoice", "future-sales-invoice-id"),
            ("supplier_bill", "missing-bill-id"),
        ]:
            with self.assertRaises(FinanceRuleError):
                allocate_received_check(check_id, target_type, target_id, 1000)
        with db_module.session_scope() as db:
            self.assertEqual(
                db.query(TreasuryCheckAllocation).filter_by(check_id=check_id).count(), 0
            )

    def test_cross_organization_and_currency_mismatch_targets_are_rejected(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
            other_org = Organization(
                code="TEST-OTHER", legal_name="Other organization",
                display_name="Other organization",
            )
            other_person = Person(person_type="company", display_name="Other supplier")
            db.add_all([other_org, other_person])
            db.flush()
            other_supplier = SupplierAccount(
                organization_id=other_org.id, person_id=other_person.id,
                account_code="OTHER-SUP", currency="IRR", is_active=True,
            )
            db.add(other_supplier)
            db.flush()
            now = datetime.now(timezone.utc)
            foreign_bill = SupplierBill(
                organization_id=other_org.id, supplier_account_id=other_supplier.id,
                supplier_invoice_no="FOREIGN-001", invoice_date=now,
                due_date=now + timedelta(days=30), currency="IRR",
                subtotal_minor=5000, tax_minor=0, total_minor=5000, status="posted",
            )
            usd_person = Person(person_type="company", display_name="USD supplier")
            db.add(usd_person)
            db.flush()
            usd_supplier = SupplierAccount(
                organization_id=organization_id, person_id=usd_person.id,
                account_code="USD-SUP", currency="USD", is_active=True,
            )
            db.add(usd_supplier)
            db.flush()
            usd_bill = SupplierBill(
                organization_id=organization_id, supplier_account_id=usd_supplier.id,
                supplier_invoice_no="USD-001", invoice_date=now,
                due_date=now + timedelta(days=30), currency="USD",
                subtotal_minor=5000, tax_minor=0, total_minor=5000, status="posted",
            )
            db.add_all([foreign_bill, usd_bill])
            db.flush()
            foreign_bill_id, usd_bill_id = foreign_bill.id, usd_bill.id
        check_id = receive_check(
            organization_id=organization_id, check_number="TEST-ORG-CURRENCY",
            amount_minor=5000, due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        with self.assertRaises(FinanceRuleError):
            allocate_received_check(check_id, "supplier_bill", foreign_bill_id, 1000)
        with self.assertRaises(FinanceRuleError):
            allocate_received_check(check_id, "supplier_bill", usd_bill_id, 1000)

    def test_supplier_bill_reservation_cannot_exceed_open_balance(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
        first = receive_check(
            organization_id=organization_id, check_number="TEST-RESERVE-1",
            amount_minor=9000, due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        second = receive_check(
            organization_id=organization_id, check_number="TEST-RESERVE-2",
            amount_minor=9000, due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        allocate_received_check(first, "supplier_bill", self.bill_one_id, 7000)
        with self.assertRaises(FinanceRuleError):
            allocate_received_check(second, "supplier_bill", self.bill_one_id, 1)
        allocate_received_check(second, "supplier_bill", self.bill_two_id, 7000)

    def test_full_reversal_is_audited_and_restores_unallocated_balance(self):
        organization_id, check_id, allocation_id = self._allocated_bounced_check()
        reverse_received_check_allocation(
            allocation_id, 7000, "Bank returned the check",
        )
        with db_module.session_scope() as db:
            check = db.get(TreasuryCheck, check_id)
            reversals = list(db.scalars(select(TreasuryCheckAllocationReversal)))
            self.assertEqual(check.status, "bounced")
            self.assertEqual(check.allocation_status, "unallocated")
            self.assertEqual(len(reversals), 1)
        row = list_check_balances(organization_id)[0]
        self.assertEqual(row["allocated_minor"], 0)
        self.assertEqual(row["remaining_minor"], 10000)
        history = get_check_history(check_id)
        self.assertIn("allocation_reversed", [event["event_code"] for event in history])

    def test_partial_reversal_preserves_remaining_allocation_and_blocks_over_release(self):
        organization_id, check_id, allocation_id = self._allocated_bounced_check()
        reverse_received_check_allocation(
            allocation_id, 3000, "Release part after bank return",
        )
        with self.assertRaises(ValueError):
            reverse_received_check_allocation(
                allocation_id, 5000, "Attempt to release more than remains",
            )
        with db_module.session_scope() as db:
            check = db.get(TreasuryCheck, check_id)
            reversals = list(db.scalars(select(TreasuryCheckAllocationReversal)))
            self.assertEqual(check.allocation_status, "partially_allocated")
            self.assertEqual(sum(row.amount_minor for row in reversals), 3000)
        self.assertEqual(list_check_balances(organization_id)[0]["allocated_minor"], 4000)

    def test_reallocation_uses_net_balance_after_partial_reversal(self):
        organization_id, check_id, allocation_id = self._allocated_bounced_check()
        reverse_received_check_allocation(
            allocation_id, 3000, "Release part after bank return",
        )
        transition_received_check(check_id=check_id, action="redeposit")
        allocate_received_check(
            check_id, "supplier_bill", self.bill_two_id, 3000,
        )
        with db_module.session_scope() as db:
            check = db.get(TreasuryCheck, check_id)
            self.assertEqual(check.allocation_status, "partially_allocated")
        balance = list_check_balances(organization_id)[0]
        self.assertEqual(balance["allocated_minor"], 7000)
        self.assertEqual(balance["remaining_minor"], 3000)

    def test_clearing_event_posts_balanced_journal_once(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
            debit = LedgerAccount(
                organization_id=organization_id,
                code="1101",
                title="Bank",
                account_type="asset",
                currency="IRR",
            )
            credit = LedgerAccount(
                organization_id=organization_id,
                code="1201",
                title="Checks receivable clearing",
                account_type="asset",
                currency="IRR",
            )
            db.add_all([debit, credit])
            db.flush()
            debit_id, credit_id = debit.id, credit.id
        configure_treasury_accounting_rule(
            organization_id=organization_id,
            event_code="clear",
            debit_account_id=debit_id,
            credit_account_id=credit_id,
        )
        check_id = receive_check(
            organization_id=organization_id,
            check_number="ACC-001",
            amount_minor=15000,
            due_date=datetime.now(timezone.utc) + timedelta(days=7),
        )
        transition_received_check(check_id=check_id, action="deposit")
        transition_received_check(check_id=check_id, action="clear")
        with db_module.session_scope() as db:
            event = db.scalar(select(TreasuryCheckEvent).where(
                TreasuryCheckEvent.check_id == check_id,
                TreasuryCheckEvent.event_code == "clear",
            ))
            self.assertEqual(event.amount_minor, 15000)
            event_id = event.id
        journal_id = post_treasury_event_journal(event_id)
        self.assertEqual(post_treasury_event_journal(event_id), journal_id)
        with db_module.session_scope() as db:
            entry = db.get(JournalEntry, journal_id)
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == journal_id
            )))
            self.assertEqual(entry.status, "posted")
            self.assertEqual(len(lines), 2)
            self.assertEqual(sum(line.debit_minor for line in lines), 15000)
            self.assertEqual(sum(line.credit_minor for line in lines), 15000)

    def test_issued_check_clearing_can_post_configured_journal(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
            bank = LedgerAccount(
                organization_id=organization_id, code="2101",
                title="Supplier payable", account_type="liability", currency="IRR",
            )
            cash = LedgerAccount(
                organization_id=organization_id, code="1101",
                title="Bank", account_type="asset", currency="IRR",
            )
            db.add_all([bank, cash])
            db.flush()
            debit_id, credit_id = bank.id, cash.id
        configure_treasury_accounting_rule(
            organization_id=organization_id,
            event_code="issued_clear",
            debit_account_id=debit_id,
            credit_account_id=credit_id,
        )
        check_id = create_issued_check(
            organization_id=organization_id,
            check_number="ACC-OUT-01",
            amount_minor=22000,
            due_date=datetime.now(timezone.utc) + timedelta(days=9),
        )
        transition_issued_check(check_id=check_id, action="issue")
        transition_issued_check(check_id=check_id, action="present")
        transition_issued_check(check_id=check_id, action="clear")
        with db_module.session_scope() as db:
            event = db.scalar(select(TreasuryCheckEvent).where(
                TreasuryCheckEvent.check_id == check_id,
                TreasuryCheckEvent.event_code == "issued_clear",
            ))
            self.assertEqual(event.amount_minor, 22000)
            event_id = event.id
        journal_id = post_treasury_event_journal(event_id)
        with db_module.session_scope() as db:
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == journal_id
            )))
            self.assertEqual(sum(line.debit_minor for line in lines), 22000)
            self.assertEqual(sum(line.credit_minor for line in lines), 22000)

    def test_treasury_event_posting_requires_explicit_account_mapping(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
        check_id = receive_check(
            organization_id=organization_id,
            check_number="ACC-NOMAP",
            amount_minor=9000,
            due_date=datetime.now(timezone.utc) + timedelta(days=6),
        )
        transition_received_check(check_id=check_id, action="deposit")
        transition_received_check(check_id=check_id, action="clear")
        with db_module.session_scope() as db:
            event = db.scalar(select(TreasuryCheckEvent).where(
                TreasuryCheckEvent.check_id == check_id,
                TreasuryCheckEvent.event_code == "clear",
            ))
            event_id = event.id
        with self.assertRaises(FinanceRuleError):
            post_treasury_event_journal(event_id)

    def test_bank_statement_suggests_matches_and_finalizes_after_confirmation(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
            bank = LedgerAccount(
                organization_id=organization_id, code="1101",
                title="Bank", account_type="asset", currency="IRR",
            )
            clearing = LedgerAccount(
                organization_id=organization_id, code="1201",
                title="Checks clearing", account_type="asset", currency="IRR",
            )
            db.add_all([bank, clearing])
            db.flush()
            bank_id, clearing_id = bank.id, clearing.id
        configure_treasury_accounting_rule(
            organization_id=organization_id,
            event_code="clear",
            debit_account_id=bank_id,
            credit_account_id=clearing_id,
        )
        check_id = receive_check(
            organization_id=organization_id,
            check_number="BANK-REC-01",
            amount_minor=15000,
            due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        transition_received_check(check_id=check_id, action="deposit")
        transition_received_check(check_id=check_id, action="clear")
        with db_module.session_scope() as db:
            event = db.scalar(select(TreasuryCheckEvent).where(
                TreasuryCheckEvent.check_id == check_id,
                TreasuryCheckEvent.event_code == "clear",
            ))
            event_id = event.id
        post_treasury_event_journal(event_id)
        opening_date = datetime.now(timezone.utc) - timedelta(days=1)
        with db_module.session_scope() as db:
            opening_equity = LedgerAccount(
                organization_id=organization_id, code="3901",
                title="Opening balance equity", account_type="liability", currency="IRR",
            )
            db.add(opening_equity)
            db.flush()
            opening_entry = JournalEntry(
                organization_id=organization_id, entry_no="BANK-OPENING-001",
                entry_date=opening_date, description="Bank opening balance",
                status="posted", source_type="test", source_id="BANK-OPENING-001",
                posted_at=opening_date,
            )
            db.add(opening_entry)
            db.flush()
            db.add_all([
                JournalLine(
                    journal_entry_id=opening_entry.id, account_id=bank_id,
                    description="Opening bank balance", debit_minor=50000,
                    credit_minor=0, currency="IRR",
                ),
                JournalLine(
                    journal_entry_id=opening_entry.id, account_id=opening_equity.id,
                    description="Opening balance equity", debit_minor=0,
                    credit_minor=50000, currency="IRR",
                ),
            ])
        statement_id = create_bank_statement(
            organization_id=organization_id,
            ledger_account_id=bank_id,
            statement_reference="BANK-STMT-001",
            statement_date=datetime.now(timezone.utc),
            currency="IRR",
            opening_balance_minor=50000,
            closing_balance_minor=65000,
        )
        line_id = add_bank_statement_line(
            statement_id=statement_id,
            line_number=1,
            transaction_date=datetime.now(timezone.utc),
            description="Check BANK-REC-01 cleared",
            amount_minor=15000,
            currency="IRR",
        )
        suggestions = suggest_bank_statement_matches(statement_id)
        self.assertEqual(suggestions[0]["line_id"], line_id)
        self.assertEqual(suggestions[0]["candidates"][0]["event_id"], event_id)
        self.assertEqual(suggestions[0]["candidates"][0]["confidence"], "high")
        confirm_bank_statement_match(line_id=line_id, treasury_event_id=event_id)
        finalize_bank_statement(statement_id)
        with db_module.session_scope() as db:
            statement = db.get(BankStatement, statement_id)
            line = db.get(BankStatementLine, line_id)
            self.assertEqual(statement.status, "reconciled")
            self.assertEqual(line.match_status, "matched")

    def test_bank_statement_matches_issued_check_as_negative_bank_movement(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
            payable = LedgerAccount(
                organization_id=organization_id, code="2101",
                title="Supplier payable", account_type="liability", currency="IRR",
            )
            bank = LedgerAccount(
                organization_id=organization_id, code="1101",
                title="Bank", account_type="asset", currency="IRR",
            )
            db.add_all([payable, bank])
            db.flush()
            payable_id, bank_id = payable.id, bank.id
        configure_treasury_accounting_rule(
            organization_id=organization_id,
            event_code="issued_clear",
            debit_account_id=payable_id,
            credit_account_id=bank_id,
        )
        check_id = create_issued_check(
            organization_id=organization_id,
            check_number="OUT-BANK-01",
            amount_minor=22000,
            due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        transition_issued_check(check_id=check_id, action="issue")
        transition_issued_check(check_id=check_id, action="present")
        transition_issued_check(check_id=check_id, action="clear")
        with db_module.session_scope() as db:
            event = db.scalar(select(TreasuryCheckEvent).where(
                TreasuryCheckEvent.check_id == check_id,
                TreasuryCheckEvent.event_code == "issued_clear",
            ))
            event_id = event.id
        post_treasury_event_journal(event_id)
        opening_date = datetime.now(timezone.utc) - timedelta(days=1)
        with db_module.session_scope() as db:
            opening_entry = JournalEntry(
                organization_id=organization_id, entry_no="BANK-OUT-OPENING",
                entry_date=opening_date, description="Bank opening balance",
                status="posted", source_type="test", source_id="BANK-OUT-OPENING",
                posted_at=opening_date,
            )
            db.add(opening_entry)
            db.flush()
            db.add_all([
                JournalLine(
                    journal_entry_id=opening_entry.id, account_id=bank_id,
                    description="Opening bank balance", debit_minor=100000,
                    credit_minor=0, currency="IRR",
                ),
                JournalLine(
                    journal_entry_id=opening_entry.id, account_id=payable_id,
                    description="Opening liability offset", debit_minor=0,
                    credit_minor=100000, currency="IRR",
                ),
            ])
        statement_id = create_bank_statement(
            organization_id=organization_id,
            ledger_account_id=bank_id,
            statement_reference="BANK-OUT-STMT",
            statement_date=datetime.now(timezone.utc),
            currency="IRR",
            opening_balance_minor=100000,
            closing_balance_minor=78000,
        )
        line_id = add_bank_statement_line(
            statement_id=statement_id,
            line_number=1,
            transaction_date=datetime.now(timezone.utc),
            description="Outgoing check OUT-BANK-01 paid",
            amount_minor=-22000,
            currency="IRR",
        )
        suggestions = suggest_bank_statement_matches(statement_id)
        self.assertEqual(suggestions[0]["candidates"][0]["event_id"], event_id)
        confirm_bank_statement_match(line_id=line_id, treasury_event_id=event_id)
        finalize_bank_statement(statement_id)

    def test_bank_statement_cannot_finalize_with_wrong_balance(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
            bank = LedgerAccount(
                organization_id=organization_id, code="1102",
                title="Bank", account_type="asset", currency="IRR",
            )
            db.add(bank)
            db.flush()
            bank_id = bank.id
        statement_id = create_bank_statement(
            organization_id=organization_id,
            ledger_account_id=bank_id,
            statement_reference="BANK-STMT-BAD",
            statement_date=datetime.now(timezone.utc),
            currency="IRR",
            opening_balance_minor=10000,
            closing_balance_minor=14000,
        )
        add_bank_statement_line(
            statement_id=statement_id,
            line_number=1,
            transaction_date=datetime.now(timezone.utc),
            description="Unidentified bank charge",
            amount_minor=3000,
            currency="IRR",
        )
        from sana_core.bank_reconciliation import ignore_bank_statement_line
        with db_module.session_scope() as db:
            line_id = db.scalar(select(BankStatementLine.id).where(BankStatementLine.statement_id == statement_id))
        ignore_bank_statement_line(line_id=line_id, reason="Bank fee reviewed")
        with self.assertRaises(BankReconciliationError):
            finalize_bank_statement(statement_id)

    def test_outgoing_check_lifecycle_is_recorded_end_to_end(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
        check_id = create_issued_check(
            organization_id=organization_id,
            check_number="OUT-001",
            amount_minor=25000,
            due_date=datetime.now(timezone.utc) + timedelta(days=15),
            memo="Supplier settlement",
        )
        transition_issued_check(check_id=check_id, action="issue")
        transition_issued_check(check_id=check_id, action="present")
        transition_issued_check(check_id=check_id, action="clear")
        with db_module.session_scope() as db:
            check = db.get(TreasuryCheck, check_id)
            self.assertEqual(check.direction, "issued")
            self.assertIsNone(check.received_at)
            self.assertIsNotNone(check.issued_at)
            self.assertEqual(check.status, "cleared")
            self.assertEqual(check.current_custodian, "bank")
        codes = [event["event_code"] for event in get_check_history(check_id)]
        self.assertEqual(
            codes,
            ["issued_check_prepared", "issued_issue", "issued_present", "issued_clear"],
        )

    def test_outgoing_check_can_be_voided_before_handover(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
        check_id = create_issued_check(
            organization_id=organization_id,
            check_number="OUT-002",
            amount_minor=8000,
            due_date=datetime.now(timezone.utc) + timedelta(days=5),
        )
        transition_issued_check(check_id=check_id, action="void")
        with db_module.session_scope() as db:
            check = db.get(TreasuryCheck, check_id)
            self.assertEqual(check.status, "voided")
            self.assertEqual(check.current_custodian, "business_custody")

    def test_reversal_is_rejected_before_bounce(self):
        with db_module.session_scope() as db:
            organization_id = db.scalar(
                select(Organization.id).where(Organization.code == "TEST-SANA")
            )
        check_id = receive_check(
            organization_id=organization_id,
            check_number="TEST-002",
            amount_minor=10000,
            due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        allocation_id = allocate_received_check(
            check_id, "supplier_bill", self.bill_two_id, 4000,
        )
        with self.assertRaises(ValueError):
            reverse_received_check_allocation(
                allocation_id, 1000, "Premature reversal",
            )


if __name__ == "__main__":
    unittest.main()
