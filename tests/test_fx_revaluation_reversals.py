"""Input validation tests for complete FX revaluation reversals."""
import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.fx_revaluation_reversals import (
    FXRevaluationReversalError,
    FXRevaluationReversalService,
)


class FXRevaluationReversalTests(unittest.TestCase):
    def service(self):
        return FXRevaluationReversalService(
            lambda: self.fail("Database must not be opened for invalid input"), None
        )

    def test_blank_reason_rejected_before_database(self):
        with self.assertRaises(FXRevaluationReversalError):
            self.service().reverse(
                ledger_id=uuid4(), original_run_id=uuid4(),
                fiscal_period_id=uuid4(), reversal_date=date(2026, 11, 29),
                reason="  ", idempotency_key="fx-rev-1",
            )

    def test_missing_idempotency_key_rejected_before_database(self):
        with self.assertRaises(FXRevaluationReversalError):
            self.service().reverse(
                ledger_id=uuid4(), original_run_id=uuid4(),
                fiscal_period_id=uuid4(), reversal_date=date(2026, 11, 29),
                reason="Correct valuation", idempotency_key="",
            )

    def test_overlong_idempotency_key_rejected_before_database(self):
        with self.assertRaises(FXRevaluationReversalError):
            self.service().reverse(
                ledger_id=uuid4(), original_run_id=uuid4(),
                fiscal_period_id=uuid4(), reversal_date=date(2026, 11, 29),
                reason="Correct valuation", idempotency_key="x" * 121,
            )


if __name__ == "__main__":
    unittest.main()
