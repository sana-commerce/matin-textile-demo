import unittest
from types import SimpleNamespace

from sana_core.finance import FinanceRuleError, validate_journal_lines


class JournalValidationTests(unittest.TestCase):
    def line(self, debit, credit, currency="IRR"):
        return SimpleNamespace(debit_minor=debit, credit_minor=credit, currency=currency)

    def test_balanced_entry_is_valid(self):
        validate_journal_lines([self.line(1000, 0), self.line(0, 1000)])

    def test_unbalanced_entry_is_rejected(self):
        with self.assertRaises(FinanceRuleError):
            validate_journal_lines([self.line(1000, 0), self.line(0, 900)])

    def test_line_cannot_be_both_debit_and_credit(self):
        with self.assertRaises(FinanceRuleError):
            validate_journal_lines([self.line(1000, 1000), self.line(0, 1000)])

    def test_zero_lines_are_rejected(self):
        with self.assertRaises(FinanceRuleError):
            validate_journal_lines([self.line(0, 0), self.line(0, 0)])

    def test_mixed_currencies_are_rejected(self):
        with self.assertRaises(FinanceRuleError):
            validate_journal_lines([self.line(1000, 0, "IRR"), self.line(0, 1000, "USD")])


if __name__ == "__main__":
    unittest.main()
