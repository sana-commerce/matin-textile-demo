import unittest
from decimal import Decimal, ROUND_HALF_UP
from sana_accounting.currency import CurrencyAmountError, convert_minor_units, from_minor_units, to_minor_units


class CurrencyMinorUnitTests(unittest.TestCase):
    def test_zero_two_and_three_digit_currency_exponents(self):
        self.assertEqual(to_minor_units("1250", 0), 1250)
        self.assertEqual(to_minor_units("12.34", 2), 1234)
        self.assertEqual(to_minor_units(Decimal("1.234"), 3), 1234)
        self.assertEqual(from_minor_units(1234, 2), Decimal("12.34"))

    def test_excess_precision_is_rejected(self):
        with self.assertRaises(CurrencyAmountError): to_minor_units("1.001", 2)
        with self.assertRaises(CurrencyAmountError): to_minor_units("1.1", 0)

    def test_float_and_non_finite_amounts_are_rejected(self):
        with self.assertRaises(CurrencyAmountError): to_minor_units(1.25, 2)
        with self.assertRaises(CurrencyAmountError): to_minor_units("NaN", 2)

    def test_fx_rounding_requires_explicit_policy(self):
        with self.assertRaises(CurrencyAmountError): convert_minor_units(100, 2, 2, "1.005")
        self.assertEqual(convert_minor_units(100, 2, 2, "1.005", rounding=ROUND_HALF_UP), 101)

    def test_different_currency_exponents(self):
        self.assertEqual(convert_minor_units(1000, 3, 2, "3.25"), 325)

    def test_invalid_exponent_rate_and_minor_unit_type(self):
        with self.assertRaises(CurrencyAmountError): to_minor_units("1", 5)
        with self.assertRaises(CurrencyAmountError): convert_minor_units(100, 2, 2, "0")
        with self.assertRaises(CurrencyAmountError): from_minor_units(True, 2)


if __name__ == "__main__":
    unittest.main()
