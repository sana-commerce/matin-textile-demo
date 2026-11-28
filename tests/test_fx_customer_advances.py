import unittest

from sana_accounting.fx_customer_advances import (
    FXCustomerAdvanceCalculationError,
    calculate_fx_advance_application,
    cumulative_reversal_component,
)


class FXCustomerAdvanceCalculationTests(unittest.TestCase):
    def calculate(self, advance_base, receivable_base, amount=5000,
                  advance_native=10000, receivable_native=10000,
                  applied_before=0, advance_base_before=0):
        return calculate_fx_advance_application(
            advance_native_total_minor=advance_native,
            advance_base_total_minor=advance_base,
            advance_native_applied_before_minor=applied_before,
            advance_base_released_before_minor=advance_base_before,
            receivable_native_open_minor=receivable_native,
            receivable_base_open_minor=receivable_base,
            application_native_minor=amount,
            advance_rounding_mode="ROUND_HALF_UP",
            receivable_rounding_mode="ROUND_HALF_UP",
        )

    def test_advance_carrying_above_receivable_carrying_is_realized_gain(self):
        result = self.calculate(4_400_000, 4_300_000)
        self.assertEqual(result.advance_base_released_minor, 2_200_000)
        self.assertEqual(result.receivable_base_settled_minor, 2_150_000)
        self.assertEqual(result.realized_gain_minor, 50_000)
        self.assertEqual(result.realized_loss_minor, 0)

    def test_advance_carrying_below_receivable_carrying_is_realized_loss(self):
        result = self.calculate(4_200_000, 4_300_000)
        self.assertEqual(result.realized_gain_minor, 0)
        self.assertEqual(result.realized_loss_minor, 50_000)

    def test_equal_carrying_values_have_no_realized_difference(self):
        result = self.calculate(4_300_000, 4_300_000)
        self.assertEqual(result.realized_gain_minor, 0)
        self.assertEqual(result.realized_loss_minor, 0)

    def test_cumulative_rounding_preserves_advance_and_receivable_totals(self):
        first = self.calculate(10, 10, amount=1, advance_native=3, receivable_native=3)
        second = self.calculate(10, 7, amount=1, advance_native=3, receivable_native=2,
                                applied_before=1, advance_base_before=first.advance_base_released_minor)
        third = self.calculate(10, 3, amount=1, advance_native=3, receivable_native=1,
                               applied_before=2,
                               advance_base_before=first.advance_base_released_minor + second.advance_base_released_minor)
        self.assertEqual(
            first.advance_base_released_minor + second.advance_base_released_minor
            + third.advance_base_released_minor, 10)
        self.assertEqual(
            first.receivable_base_settled_minor + second.receivable_base_settled_minor
            + third.receivable_base_settled_minor, 10)

    def test_application_uses_revalued_current_open_advance_carrying_balance(self):
        result = calculate_fx_advance_application(
            advance_native_total_minor=7000,
            advance_base_total_minor=3_150_000,
            advance_native_applied_before_minor=0,
            advance_base_released_before_minor=0,
            receivable_native_open_minor=7000,
            receivable_base_open_minor=3_080_000,
            application_native_minor=3000,
            advance_rounding_mode="ROUND_HALF_UP",
            receivable_rounding_mode="ROUND_HALF_UP",
        )
        self.assertEqual(result.advance_base_released_minor, 1_350_000)
        self.assertEqual(result.receivable_base_settled_minor, 1_320_000)
        final = calculate_fx_advance_application(
            advance_native_total_minor=4000,
            advance_base_total_minor=1_800_000,
            advance_native_applied_before_minor=0,
            advance_base_released_before_minor=0,
            receivable_native_open_minor=4000,
            receivable_base_open_minor=1_760_000,
            application_native_minor=4000,
            advance_rounding_mode="ROUND_HALF_UP",
            receivable_rounding_mode="ROUND_HALF_UP",
        )
        self.assertEqual(final.advance_base_released_minor, 1_800_000)

    def test_partial_reversal_cumulative_rounding_restores_exact_components(self):
        adv = [cumulative_reversal_component(
            original_component_minor=10, original_native_minor=3,
            native_reversed_before_minor=i, component_reversed_before_minor=prior,
            reversal_native_minor=1, rounding_mode="ROUND_HALF_UP")
            for i, prior in ((0, 0), (1, 3), (2, 7))]
        ar = [cumulative_reversal_component(
            original_component_minor=9, original_native_minor=3,
            native_reversed_before_minor=i, component_reversed_before_minor=prior,
            reversal_native_minor=1, rounding_mode="ROUND_HALF_UP")
            for i, prior in ((0, 0), (1, 3), (2, 6))]
        gain = [cumulative_reversal_component(
            original_component_minor=1, original_native_minor=3,
            native_reversed_before_minor=i, component_reversed_before_minor=prior,
            reversal_native_minor=1, rounding_mode="ROUND_HALF_UP")
            for i, prior in ((0, 0), (1, 0), (2, 1))]
        self.assertEqual(sum(adv), 10)
        self.assertEqual(sum(ar), 9)
        self.assertEqual(sum(gain), 1)

    def test_application_cannot_exceed_advance_or_receivable(self):
        with self.assertRaises(FXCustomerAdvanceCalculationError):
            self.calculate(100, 100, amount=11, advance_native=10)
        with self.assertRaises(FXCustomerAdvanceCalculationError):
            self.calculate(100, 100, amount=11, advance_native=20, receivable_native=10)

    def test_reversal_cannot_exceed_original_native_amount(self):
        with self.assertRaises(FXCustomerAdvanceCalculationError):
            cumulative_reversal_component(
                original_component_minor=10, original_native_minor=3,
                native_reversed_before_minor=2, component_reversed_before_minor=7,
                reversal_native_minor=2, rounding_mode="ROUND_HALF_UP")


if __name__ == "__main__":
    unittest.main()
