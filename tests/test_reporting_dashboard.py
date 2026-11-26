import unittest
from unittest.mock import patch

from sana_core.reporting_web import render_reports_dashboard, reporting_response


class ReportingDashboardTests(unittest.TestCase):
    def setUp(self):
        self.report = {
            "report_code": "production_waste_lifecycle",
            "title": "Production Waste Lifecycle",
            "organization_id": "org-1",
            "filters": {},
            "data": {
                "summary": {"measured_waste_quantity": "12.000",
                            "unclassified_quantity": "2.000"},
                "value_summary_by_currency": {"IRR": {"remaining_minor": 400}},
                "operations": [{
                    "production_order_no": "PO-1", "operation_code": "CUT",
                    "unclassified_quantity": "2.000",
                    "dispositions": [{
                        "reference": "<script>alert(1)</script>",
                        "classification": "recoverable", "quantity": "6",
                        "lot_code": "LOT-1", "quality_status": "available",
                        "remaining_carrying_value_minor": 400,
                    }],
                }],
            },
        }

    def test_dashboard_renders_responsive_filters_summary_and_export_links(self):
        html = render_reports_dashboard(report=self.report,
                                        selected_code="production_waste_lifecycle",
                                        production_order_id="PO-1")
        self.assertIn("direction:rtl", html)
        self.assertIn("نمایش گزارش", html)
        self.assertIn("دریافت Excel", html)
        self.assertIn("دریافت PDF", html)
        self.assertIn("ضایعات اندازه‌گیری‌شده", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>alert(1)</script>", html)

    @patch("sana_core.reporting_web.has_permission", return_value=False)
    def test_dashboard_denies_user_without_view_permission(self, _permission):
        status, headers, body = reporting_response(
            user_id="u1", organization_id="org1",
            report_code="production_waste_lifecycle")
        self.assertEqual(status, 403)
        self.assertIn("دسترسی", body.decode())

    @patch("sana_core.reporting_web.has_permission", return_value=True)
    @patch("sana_core.reporting_web.run_report")
    def test_dashboard_uses_trusted_organization_scope(self, run, _permission):
        run.return_value = self.report
        status, headers, body = reporting_response(
            user_id="u1", organization_id="trusted-org",
            report_code="production_waste_lifecycle",
            filters={"production_order_id": "PO-1"})
        self.assertEqual(status, 200)
        run.assert_called_once_with(
            organization_id="trusted-org",
            report_code="production_waste_lifecycle",
            filters={"production_order_id": "PO-1"})
        self.assertIn("گزارش".encode("utf-8"), body)

    @patch("sana_core.reporting_web.has_permission", return_value=True)
    @patch("sana_core.reporting_web.run_report")
    @patch("sana_core.reporting_web.export_report_xlsx", return_value=b"excel")
    def test_excel_download_requires_export_permission(self, export, run, permission):
        run.return_value = self.report
        status, headers, body = reporting_response(
            user_id="u1", organization_id="org1",
            report_code="production_waste_lifecycle", output_format="xlsx")
        self.assertEqual(status, 200)
        self.assertIn("spreadsheetml", dict(headers)["Content-Type"])
        self.assertEqual(body, b"excel")
        self.assertEqual(permission.call_count, 2)

    @patch("sana_core.reporting_web.has_permission", side_effect=[True, False])
    @patch("sana_core.reporting_web.run_report")
    def test_excel_download_denied_without_export_permission(self, run, _permission):
        run.return_value = self.report
        status, headers, body = reporting_response(
            user_id="u1", organization_id="org1",
            report_code="production_waste_lifecycle", output_format="xlsx")
        self.assertEqual(status, 403)
        self.assertIn("خروجی", body.decode())


if __name__ == "__main__":
    unittest.main()
