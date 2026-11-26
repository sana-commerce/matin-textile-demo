import unittest
from io import BytesIO
from zipfile import ZipFile

from openpyxl import load_workbook

from sana_core.reporting import (
    ReportError, export_report_pdf, export_report_xlsx, run_report,
)


class ReportingExportTests(unittest.TestCase):
    def setUp(self):
        self.report = {
            "report_code": "production_waste_lifecycle",
            "title": "Production Waste Lifecycle",
            "organization_id": "org-1",
            "filters": {},
            "data": {
                "summary": {
                    "measured_waste_quantity": "12.000",
                    "classified_quantity": "10.000",
                    "unclassified_quantity": "2.000",
                    "reused_quantity": "3.000",
                    "sold_quantity": "2.000",
                    "other_exit_quantity": "1.000",
                },
                "value_summary_by_currency": {
                    "IRR": {"capitalized_minor": 10000, "reused_minor": 3000,
                            "sold_minor": 2000, "other_exit_minor": 1000,
                            "remaining_minor": 4000},
                },
                "operations": [{
                    "production_order_no": "PO-1", "operation_code": "CUT",
                    "operation_title": "Cutting", "operation_status": "completed",
                    "base_unit": "meter", "measured_waste_quantity": "12",
                    "classified_quantity": "10", "unclassified_quantity": "2",
                    "dispositions": [{
                        "reference": "SCRAP-1", "classification": "recoverable",
                        "quantity": "6", "reason": "Fabric offcuts",
                        "recovered_item_title": "Cotton scrap", "lot_code": "LOT-1",
                        "quality_status": "available", "currency": "IRR",
                        "valuation_amount_minor": 6000, "reused_quantity": "3",
                        "sold_quantity": "2", "other_exit_quantity": "1",
                        "on_hand_quantity": "4", "reserved_quantity": "1",
                        "available_quantity": "3", "remaining_carrying_value_minor": 4000,
                        "valuation_status": "valued",
                        "production_reuse": [{
                            "type": "production_reuse", "quantity": "3",
                            "reference": "PO-2", "currency": "IRR", "amount_minor": 3000,
                        }],
                        "exits": [{
                            "type": "sale", "quantity": "2", "reference": "INV-1",
                            "currency": "IRR", "amount_minor": 2000,
                            "invoice_id": "inv-1", "journal_entry_id": "je-1",
                        }, {
                            "type": "disposal", "quantity": "1", "reference": "EXIT-1",
                            "currency": "IRR", "amount_minor": 1000,
                            "journal_entry_id": "je-2",
                        }],
                    }],
                }],
            },
        }

    def test_excel_export_has_summary_and_traceability_sheets(self):
        payload = export_report_xlsx(self.report)
        self.assertTrue(payload.startswith(b"PK"))
        workbook = load_workbook(BytesIO(payload), read_only=True)
        self.assertEqual(workbook.sheetnames, ["Summary", "Operations", "Dispositions", "Events"])
        events = list(workbook["Events"].values)
        self.assertEqual(len(events), 3)
        self.assertIn("INV-1", [row[5] for row in events])

    def test_pdf_export_returns_valid_pdf(self):
        payload = export_report_pdf(self.report)
        self.assertTrue(payload.startswith(b"%PDF"))
        self.assertGreater(len(payload), 1000)

    def test_registry_rejects_unknown_report_and_unknown_filter(self):
        with self.assertRaises(ReportError):
            run_report(organization_id="org-1", report_code="not-registered")
        with self.assertRaises(ReportError):
            run_report(organization_id="org-1", report_code="production_waste_lifecycle",
                       filters={"unapproved": "x"})

    def test_pdf_requires_unicode_font_for_persian_text(self):
        report = dict(self.report)
        report["title"] = "گزارش ضایعات"
        with self.assertRaises(ReportError):
            export_report_pdf(report, font_path=None)


if __name__ == "__main__":
    unittest.main()
