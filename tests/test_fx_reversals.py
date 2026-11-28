"""Validation and deterministic proportional allocation tests for FX reversals."""
import unittest
from decimal import ROUND_DOWN, ROUND_HALF_UP
from uuid import uuid4

from sana_accounting.fx_reversals import FXReversalError, FXSettlementReversalService


class FXSettlementReversalTests(unittest.TestCase):
    def service(self):
        return FXSettlementReversalService(
            lambda: self.fail("DB must not be opened for invalid inputs"), None, None)

    def test_zero_reversal_amount_rejected_before_database(self):
        with self.assertRaises(FXReversalError):
            self.service().reverse_and_refund(
                ledger_id=uuid4(), settlement_id=uuid4(), obligation_amount_minor=0,
                refund_transaction=None, refund_exchange_rate_id=None,
                rounding_mode="ROUND_HALF_UP", reason="correction", idempotency_key="rev-1")

    def test_unsupported_rounding_mode_rejected(self):
        with self.assertRaises(FXReversalError):
            self.service().reverse_and_refund(
                ledger_id=uuid4(), settlement_id=uuid4(), obligation_amount_minor=1,
                refund_transaction=None, refund_exchange_rate_id=None,
                rounding_mode="unknown", reason="correction", idempotency_key="rev-1")

    def test_missing_reason_rejected(self):
        with self.assertRaises(FXReversalError):
            self.service().reverse_and_refund(
                ledger_id=uuid4(), settlement_id=uuid4(), obligation_amount_minor=1,
                refund_transaction=None, refund_exchange_rate_id=None,
                rounding_mode="ROUND_HALF_UP", reason=" ", idempotency_key="rev-1")

    def test_cumulative_rounding_preserves_exact_original_total(self):
        target_1 = self.service()._proportional_target(100, 1, 3, ROUND_HALF_UP)
        target_2 = self.service()._proportional_target(100, 2, 3, ROUND_HALF_UP)
        target_3 = self.service()._proportional_target(100, 3, 3, ROUND_HALF_UP)
        self.assertEqual((target_1, target_2, target_3), (33, 67, 100))
        self.assertEqual((target_2-target_1)+(target_3-target_2), 67)

    def test_round_down_final_allocation_keeps_remainder(self):
        targets = [self.service()._proportional_target(100, n, 3, ROUND_DOWN)
                   for n in (1, 2, 3)]
        deltas = [targets[0], targets[1]-targets[0], targets[2]-targets[1]]
        self.assertEqual(deltas, [33, 33, 34])
        self.assertEqual(sum(deltas), 100)


if __name__ == "__main__":
    unittest.main()
