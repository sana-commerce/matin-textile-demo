import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.fx_reconciliation import (
    FXControlReconciliationError, build_fx_control_reconciliation,
    build_fx_discrepancy_report,
)


class FXControlReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.ledger_id = uuid4()
        self.period_id = uuid4()
        self.as_of = date(2026, 12, 31)

    def test_balanced_receivable_and_payable_control_accounts_pass(self):
        report = build_fx_control_reconciliation(
            ledger_id=self.ledger_id, fiscal_period_id=self.period_id,
            as_of_date=self.as_of, base_currency="IRR",
            obligation_rows=[
                ("receivable", "USD", 10000, 4200000, 1),
                ("payable", "EUR", 5000, 2300000, 1),
                ("customer_advance", "USD", 2000, 840000, 1),
            ],
            ledger_rows=[
                ("receivable", "USD", 10000, 4200000),
                ("payable", "EUR", -5000, -2300000),
                ("customer_advance", "USD", -2000, -840000),
            ],
        )
        self.assertTrue(report.passed)
        self.assertEqual(report.currency_checks[0].difference_minor, 0)
        self.assertEqual(
            {row.direction: row.difference_minor for row in report.base_checks},
            {"receivable": 0, "payable": 0, "customer_advance": 0},
        )

    def test_foreign_currency_difference_fails(self):
        report = build_fx_control_reconciliation(
            ledger_id=self.ledger_id, fiscal_period_id=self.period_id,
            as_of_date=self.as_of, base_currency="IRR",
            obligation_rows=[("receivable", "USD", 10000, 4200000, 1)],
            ledger_rows=[("receivable", "USD", 9900, 4200000)],
        )
        self.assertFalse(report.passed)
        self.assertEqual(report.currency_checks[0].difference_minor, -100)

    def test_base_carrying_difference_fails_even_when_foreign_amount_matches(self):
        report = build_fx_control_reconciliation(
            ledger_id=self.ledger_id, fiscal_period_id=self.period_id,
            as_of_date=self.as_of, base_currency="IRR",
            obligation_rows=[("receivable", "USD", 10000, 4200000, 1)],
            ledger_rows=[("receivable", "USD", 10000, 4190000)],
        )
        self.assertFalse(report.passed)
        self.assertEqual(report.base_checks[0].difference_minor, -10000)

    def test_missing_fx_opening_snapshot_blocks_reconciliation(self):
        report = build_fx_control_reconciliation(
            ledger_id=self.ledger_id, fiscal_period_id=self.period_id,
            as_of_date=self.as_of, base_currency="IRR",
            obligation_rows=[("payable", "USD", 10000, None, 2)],
            ledger_rows=[("payable", "USD", -10000, -4200000)],
        )
        self.assertFalse(report.passed)
        self.assertEqual(report.missing_base_snapshots, 2)

    def test_later_activity_blocks_historical_reconstruction(self):
        report = build_fx_control_reconciliation(
            ledger_id=self.ledger_id, fiscal_period_id=self.period_id,
            as_of_date=self.as_of, base_currency="IRR",
            obligation_rows=[("receivable", "USD", 10000, 4200000, 1)],
            ledger_rows=[("receivable", "USD", 10000, 4200000)],
            later_activity_blockers=["settlement_activity_after_cutoff"],
        )
        self.assertFalse(report.passed)
        self.assertIn("settlement_activity_after_cutoff", report.later_activity_blockers)

    def test_missing_control_account_mapping_blocks_reconciliation(self):
        report = build_fx_control_reconciliation(
            ledger_id=self.ledger_id, fiscal_period_id=self.period_id,
            as_of_date=self.as_of, base_currency="IRR",
            obligation_rows=[], ledger_rows=[],
            missing_mappings=["accounts_payable"],
        )
        self.assertFalse(report.passed)
        self.assertEqual(report.missing_mappings, ("accounts_payable",))

    def test_discrepancy_report_groups_actionable_blockers(self):
        source = build_fx_control_reconciliation(
            ledger_id=self.ledger_id, fiscal_period_id=self.period_id,
            as_of_date=self.as_of, base_currency="IRR",
            obligation_rows=[
                ("receivable", "USD", 10000, None, 1),
                ("payable", "EUR", 5000, 2300000, 1),
            ],
            ledger_rows=[
                ("receivable", "USD", 9900, 4190000),
                ("payable", "EUR", -5000, -2290000),
            ],
            missing_mappings=["accounts_payable"],
            later_activity_blockers=["settlement_activity_after_cutoff"],
        )
        report = build_fx_discrepancy_report(source)
        self.assertFalse(report.passed)
        self.assertEqual(report.discrepancy_count, len(report.discrepancies))
        codes = {item.code for item in report.discrepancies}
        self.assertIn("MISSING_CONTROL_ACCOUNT_MAPPING", codes)
        self.assertIn("MISSING_FX_CARRYING_SNAPSHOT", codes)
        self.assertIn("SETTLEMENT_ACTIVITY_AFTER_CUTOFF", codes)
        self.assertIn("NATIVE_CURRENCY_CONTROL_MISMATCH", codes)
        self.assertIn("BASE_CARRYING_VALUE_MISMATCH", codes)
        self.assertTrue(all(item.severity == "blocking" for item in report.discrepancies))
        self.assertTrue(all(item.recommended_action for item in report.discrepancies))

    def test_balanced_report_has_no_discrepancies(self):
        source = build_fx_control_reconciliation(
            ledger_id=self.ledger_id, fiscal_period_id=self.period_id,
            as_of_date=self.as_of, base_currency="IRR",
            obligation_rows=[("receivable", "USD", 10000, 4200000, 1)],
            ledger_rows=[("receivable", "USD", 10000, 4200000)],
        )
        report = build_fx_discrepancy_report(source)
        self.assertTrue(report.passed)
        self.assertEqual(report.discrepancy_count, 0)
        self.assertEqual(report.discrepancies, ())

    def test_invalid_currency_or_direction_rejected(self):
        with self.assertRaises(FXControlReconciliationError):
            build_fx_control_reconciliation(
                ledger_id=self.ledger_id, fiscal_period_id=self.period_id,
                as_of_date=self.as_of, base_currency="IRR",
                obligation_rows=[("receivable", "US", 10, 100, 1)],
                ledger_rows=[],
            )


if __name__ == "__main__":
    unittest.main()
