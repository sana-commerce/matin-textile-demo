import unittest
from uuid import uuid4

from sana_accounting.posting import JournalLine, PostingError, validate_lines


class JournalValidationTests(unittest.TestCase):
    def test_balanced_journal_is_accepted(self):
        validate_lines([
            JournalLine(uuid4(), "IRR", debit_minor=12500, base_debit_minor=12500),
            JournalLine(uuid4(), "IRR", credit_minor=12500, base_credit_minor=12500),
        ])

    def test_unbalanced_journal_is_rejected(self):
        with self.assertRaises(PostingError):
            validate_lines([
                JournalLine(uuid4(), "IRR", debit_minor=100, base_debit_minor=100),
                JournalLine(uuid4(), "IRR", credit_minor=90, base_credit_minor=90),
            ])

    def test_line_cannot_have_both_sides(self):
        with self.assertRaises(PostingError):
            validate_lines([
                JournalLine(uuid4(), "IRR", debit_minor=10, credit_minor=10,
                            base_debit_minor=10),
                JournalLine(uuid4(), "IRR", credit_minor=10, base_credit_minor=10),
            ])

    def test_float_amounts_are_rejected(self):
        with self.assertRaises(PostingError):
            validate_lines([
                JournalLine(uuid4(), "IRR", debit_minor=1.5, base_debit_minor=1),
                JournalLine(uuid4(), "IRR", credit_minor=1, base_credit_minor=1),
            ])


if __name__ == "__main__":
    unittest.main()
