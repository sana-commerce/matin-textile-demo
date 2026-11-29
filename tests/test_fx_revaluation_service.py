"""Input validation tests for the unified FX revaluation service."""
import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.fx_revaluation_service import FXRevaluationError, FXRevaluationService


class FXRevaluationServiceTests(unittest.TestCase):
    def service(self):
        return FXRevaluationService(
            lambda: self.fail("Database must not be opened for invalid input"), None
        )

    def test_overlong_idempotency_key_rejected_before_database(self):
        with self.assertRaises(FXRevaluationError):
            self.service().revalue(
                ledger_id=uuid4(), fiscal_period_id=uuid4(),
                as_of_date=date(2026, 11, 29), closing_rate_ids={},
                rounding_mode="ROUND_HALF_UP", idempotency_key="x" * 106,
            )

    def test_unsupported_rounding_rejected_before_database(self):
        with self.assertRaises(FXRevaluationError):
            self.service().revalue(
                ledger_id=uuid4(), fiscal_period_id=uuid4(),
                as_of_date=date(2026, 11, 29), closing_rate_ids={},
                rounding_mode="UNSUPPORTED", idempotency_key="fx-revalue-1",
            )


if __name__ == "__main__":
    unittest.main()
