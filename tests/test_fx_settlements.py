import unittest
from decimal import Decimal
from sana_accounting.fx_settlements import FXSettlementError, calculate_open_item_revaluation, calculate_realized_fx

class FXSettlementTests(unittest.TestCase):
    def test_partial_foreign_payment_receivable_gain(self):
        r = calculate_realized_fx(direction="receivable", obligation_currency="USD",
            settlement_currency="EUR", base_currency="IRR", obligation_outstanding_minor=1000000,
            obligation_settlement_minor=250000, carrying_base_outstanding_minor=420000000,
            settlement_amount_minor=240000, obligation_minor_digits=2, settlement_minor_digits=2,
            base_minor_digits=0, obligation_base_rate="42000", settlement_base_rate=Decimal("46000"),
            rounding="half_up")
        self.assertEqual((r.carrying_base_minor, r.settlement_base_minor), (105000000, 110400000))
        self.assertEqual((r.realized_gain_minor, r.realized_loss_minor), (5400000, 0))

    def test_payable_payment_more_expensive_is_loss(self):
        r = calculate_realized_fx(direction="payable", obligation_currency="USD",
            settlement_currency="EUR", base_currency="IRR", obligation_outstanding_minor=1000000,
            obligation_settlement_minor=1000000, carrying_base_outstanding_minor=420000000,
            settlement_amount_minor=950000, obligation_minor_digits=2, settlement_minor_digits=2,
            base_minor_digits=0, obligation_base_rate="42000", settlement_base_rate="46000",
            rounding="half_up")
        self.assertEqual(r.settlement_base_minor, 437000000)
        self.assertEqual(r.realized_loss_minor, 17000000)

    def test_cheaper_payable_settlement_is_gain(self):
        r = calculate_realized_fx(direction="payable", obligation_currency="USD",
            settlement_currency="USD", base_currency="IRR", obligation_outstanding_minor=10000,
            obligation_settlement_minor=10000, carrying_base_outstanding_minor=420000000,
            settlement_amount_minor=1000000, obligation_minor_digits=2, settlement_minor_digits=2,
            base_minor_digits=0, obligation_base_rate="42000", settlement_base_rate="40000",
            rounding="half_up")
        self.assertEqual(r.realized_gain_minor, 20000000)

    def test_receivable_revaluation_gain_and_payable_revaluation_loss(self):
        args = dict(obligation_currency="USD", base_currency="IRR", outstanding_minor=1000000,
            carrying_base_minor=420000000, obligation_minor_digits=2, base_minor_digits=0,
            closing_base_rate="45000", rounding="half_up")
        rec = calculate_open_item_revaluation(direction="receivable", **args)
        pay = calculate_open_item_revaluation(direction="payable", **args)
        self.assertEqual(rec.unrealized_gain_minor, 30000000)
        self.assertEqual(pay.unrealized_loss_minor, 30000000)

    def test_customer_advance_liability_revaluation_gain_and_loss(self):
        args = dict(obligation_currency="USD", base_currency="IRR", outstanding_minor=10000,
            carrying_base_minor=420000, obligation_minor_digits=2, base_minor_digits=0,
            rounding="half_up")
        lower = calculate_open_item_revaluation(direction="payable",closing_base_rate="41000",**args)
        higher = calculate_open_item_revaluation(direction="payable",closing_base_rate="43000",**args)
        self.assertEqual((lower.unrealized_gain_minor,lower.unrealized_loss_minor),(10000,0))
        self.assertEqual((higher.unrealized_gain_minor,higher.unrealized_loss_minor),(0,10000))

    def test_float_nan_and_nonpositive_rates_rejected(self):
        for rate in (1.2, "NaN", "Infinity", "0"):
            with self.subTest(rate=rate), self.assertRaises(FXSettlementError):
                calculate_open_item_revaluation(direction="receivable", obligation_currency="USD",
                    base_currency="IRR", outstanding_minor=100, carrying_base_minor=42000,
                    obligation_minor_digits=2, base_minor_digits=0, closing_base_rate=rate,
                    rounding="half_up")

    def test_rounding_policy_is_mandatory(self):
        with self.assertRaises(FXSettlementError):
            calculate_open_item_revaluation(direction="payable", obligation_currency="USD",
                base_currency="IRR", outstanding_minor=100, carrying_base_minor=42000,
                obligation_minor_digits=2, base_minor_digits=0, closing_base_rate="42000",
                rounding="")

    def test_revaluation_rejects_zero_base_value_after_rounding(self):
        with self.assertRaises(FXSettlementError):
            calculate_open_item_revaluation(direction="receivable", obligation_currency="USD",
                base_currency="IRR", outstanding_minor=100, carrying_base_minor=1,
                obligation_minor_digits=2, base_minor_digits=0,
                closing_base_rate="0.0000001", rounding="half_up")

    def test_partial_allocation_cannot_exceed_outstanding(self):
        with self.assertRaises(FXSettlementError):
            calculate_realized_fx(direction="receivable", obligation_currency="USD",
                settlement_currency="EUR", base_currency="IRR", obligation_outstanding_minor=100,
                obligation_settlement_minor=101, carrying_base_outstanding_minor=42000,
                settlement_amount_minor=100, obligation_minor_digits=2, settlement_minor_digits=2,
                base_minor_digits=0, obligation_base_rate="42000", settlement_base_rate="46000",
                rounding="half_up")

if __name__ == "__main__":
    unittest.main()
