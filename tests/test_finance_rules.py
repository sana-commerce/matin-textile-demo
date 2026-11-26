import unittest
from types import SimpleNamespace

from sana_core.finance import FinanceRuleError, validate_journal_lines, _allocation_status, _net_allocated_total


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


    def test_partial_check_allocation_keeps_remaining_balance_open(self):
        self.assertEqual(_allocation_status(10000, 2500), "partially_allocated")

    def test_fully_allocated_check_is_closed(self):
        self.assertEqual(_allocation_status(10000, 10000), "allocated")

    def test_allocation_above_check_amount_is_rejected(self):
        with self.assertRaises(FinanceRuleError):
            _allocation_status(10000, 10001)

    def test_zero_remaining_allocation_is_unallocated(self):
        self.assertEqual(_allocation_status(10000, 0), "unallocated")

    def test_full_reversal_returns_check_to_unallocated_state(self):
        net = _net_allocated_total(10000, 10000)
        self.assertEqual(_allocation_status(10000, net), "unallocated")

    def test_partial_reversal_leaves_partial_allocation(self):
        net = _net_allocated_total(10000, 4000)
        self.assertEqual(_allocation_status(10000, net), "partially_allocated")

    def test_net_allocations_subtract_reversals(self):
        self.assertEqual(_net_allocated_total(8000, 3000), 5000)

    def test_reversal_cannot_exceed_original_allocations(self):
        with self.assertRaises(FinanceRuleError):
            _net_allocated_total(3000, 4000)

    def test_zero_check_amount_is_rejected(self):
        with self.assertRaises(FinanceRuleError):
            _allocation_status(0, 0)

if __name__ == "__main__":
    unittest.main()
