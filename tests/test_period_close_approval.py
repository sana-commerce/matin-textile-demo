"""Validation tests for the fiscal-period close approval workflow."""
import unittest
from uuid import uuid4

from sana_accounting.period_close_approval import (
    FiscalPeriodCloseApprovalError,
    FiscalPeriodCloseApprovalService,
)


class FiscalPeriodCloseApprovalValidationTests(unittest.TestCase):
    def service(self):
        return FiscalPeriodCloseApprovalService(lambda: self.fail("Database must not be opened"))

    def test_authenticated_requester_required(self):
        with self.assertRaises(FiscalPeriodCloseApprovalError):
            self.service().request(
                ledger_id=uuid4(), fiscal_period_id=uuid4(),
                request_reason="Period close", idempotency_key="period-close-1",
            )

    def test_request_reason_required(self):
        with self.assertRaises(FiscalPeriodCloseApprovalError):
            self.service().request(
                ledger_id=uuid4(), fiscal_period_id=uuid4(),
                request_reason=" ", idempotency_key="period-close-1",
                requested_by=uuid4(),
            )

    def test_request_idempotency_key_required(self):
        with self.assertRaises(FiscalPeriodCloseApprovalError):
            self.service().request(
                ledger_id=uuid4(), fiscal_period_id=uuid4(),
                request_reason="Period close", idempotency_key="",
                requested_by=uuid4(),
            )

    def test_approver_required(self):
        with self.assertRaises(FiscalPeriodCloseApprovalError):
            self.service().approve(request_id=uuid4(), approver_id=None)

    def test_rejection_requires_actor_and_reason(self):
        with self.assertRaises(FiscalPeriodCloseApprovalError):
            self.service().reject(request_id=uuid4(), reviewer_id=uuid4(), reason=" ")


if __name__ == "__main__":
    unittest.main()
