import unittest
from datetime import date, datetime, timezone

from sana_core.treasury_reports import summarize_check_balances


class TreasuryReportSummaryTests(unittest.TestCase):
    def test_separates_face_value_allocated_and_remaining(self):
        result = summarize_check_balances([
            {"currency": "IRR", "amount_minor": 10000, "allocated_minor": 2500,
             "status": "deposited", "due_date": date(2026, 11, 30)},
            {"currency": "IRR", "amount_minor": 5000, "allocated_minor": 5000,
             "status": "cleared", "due_date": date(2026, 11, 20)},
        ], as_of=datetime(2026, 11, 26, tzinfo=timezone.utc))
        irr = result["by_currency"]["IRR"]
        self.assertEqual(irr["face_value_minor"], 15000)
        self.assertEqual(irr["allocated_minor"], 7500)
        self.assertEqual(irr["unallocated_minor"], 7500)
        self.assertEqual(irr["remaining_minor"], 7500)
        self.assertEqual(result["due_within_7_days_count"], 1)

    def test_overdue_count_only_includes_open_checks_with_remaining_balance(self):
        result = summarize_check_balances([
            {"currency": "IRR", "amount_minor": 1000, "allocated_minor": 0,
             "status": "bounced", "due_date": date(2026, 11, 20)},
            {"currency": "IRR", "amount_minor": 1000, "allocated_minor": 1000,
             "status": "in_custody", "due_date": date(2026, 11, 20)},
        ], as_of=datetime(2026, 11, 26, tzinfo=timezone.utc))
        self.assertEqual(result["overdue_check_count"], 1)


if __name__ == "__main__":
    unittest.main()
