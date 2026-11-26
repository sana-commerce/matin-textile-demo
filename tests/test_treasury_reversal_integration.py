import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.finance import allocate_received_check, reverse_received_check_allocation
from sana_core.models import (
    Base, Organization, TreasuryCheck, TreasuryCheckAllocationReversal,
)
from sana_core.treasury import (create_issued_check, receive_check, transition_issued_check, transition_received_check)
from sana_core.treasury_reports import list_check_balances, get_check_history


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
            db.add(Organization(
                code="TEST-SANA",
                legal_name="SANA Test Organization",
                display_name="SANA Test",
            ))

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
            check_id, "supplier_payable", "PAYABLE-1", 7000,
        )
        transition_received_check(check_id=check_id, action="deposit")
        transition_received_check(check_id=check_id, action="bounce")
        return organization_id, check_id, allocation_id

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
            check_id, "supplier_payable", "PAYABLE-2", 4000,
        )
        with self.assertRaises(ValueError):
            reverse_received_check_allocation(
                allocation_id, 1000, "Premature reversal",
            )


if __name__ == "__main__":
    unittest.main()
