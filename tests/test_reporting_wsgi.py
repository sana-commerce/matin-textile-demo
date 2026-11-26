import unittest
from unittest.mock import patch

from sana_core import reporting
from sana_core.reporting_wsgi import create_reports_wsgi_app


class GenericReportRegistrationTests(unittest.TestCase):
    def test_engine_can_register_report_and_use_shared_runner(self):
        code = "test_engine_health"
        reporting.register_report(
            code=code, title="Engine Health", description="Generic test report",
            filters={"period"}, generator=lambda organization_id, period: {
                "summary": {"period": period}, "operations": [],
            },
        )
        try:
            result = reporting.run_report(
                organization_id="org-1", report_code=code,
                filters={"period": "month"},
            )
            self.assertEqual(result["data"]["summary"]["period"], "month")
            self.assertEqual(result["organization_id"], "org-1")
        finally:
            reporting.REPORT_REGISTRY.pop(code, None)

    def test_registration_rejects_duplicate_and_bad_filters(self):
        with self.assertRaises(reporting.ReportError):
            reporting.register_report(
                code="production_waste_lifecycle", title="Duplicate",
                description="Duplicate", filters=set(), generator=lambda **kw: {},
            )
        with self.assertRaises(reporting.ReportError):
            reporting.register_report(
                code="bad_filter", title="Bad", description="Bad",
                filters={"not-valid"}, generator=lambda **kw: {},
            )


class ReportsWSGITests(unittest.TestCase):
    def call_app(self, path="/manage/reports", query="", environ_extra=None):
        app = create_reports_wsgi_app()
        environ = {
            "REQUEST_METHOD": "GET", "PATH_INFO": path,
            "QUERY_STRING": query, "SERVER_NAME": "localhost",
            "SERVER_PORT": "8000", "wsgi.url_scheme": "http",
            "wsgi.input": __import__("io").BytesIO(),
        }
        environ.update(environ_extra or {})
        captured = {}
        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)
        body = b"".join(app(environ, start_response))
        return captured, body

    @patch("sana_core.reporting_wsgi.reporting_response")
    @patch("sana_core.reporting_wsgi._identity", return_value=("user-1", "org-trusted"))
    def test_dashboard_route_uses_trusted_context(self, identity, response):
        response.return_value = (200, [("Content-Type", "text/html; charset=utf-8")], b"dashboard")
        result, body = self.call_app()
        self.assertTrue(result["status"].startswith("200"))
        self.assertEqual(body, b"dashboard")
        self.assertEqual(response.call_args.kwargs["organization_id"], "org-trusted")

    @patch("sana_core.reporting_wsgi._identity", return_value=(None, None))
    def test_dashboard_requires_login(self, _identity):
        result, body = self.call_app()
        self.assertTrue(result["status"].startswith("401"))

    @patch("sana_core.reporting_wsgi._identity", return_value=("user-1", None))
    def test_multi_org_requires_trusted_active_org_context(self, _identity):
        result, body = self.call_app()
        self.assertTrue(result["status"].startswith("400"))
        self.assertIn("sana.organization_id".encode(), body)

    @patch("sana_core.reporting_wsgi.reporting_response")
    @patch("sana_core.reporting_wsgi._identity", return_value=("user-1", "org-1"))
    def test_export_route_passes_requested_format(self, identity, response):
        response.return_value = (200, [
            ("Content-Type", "application/pdf"),
            ("Content-Disposition", 'attachment; filename="report.pdf"'),
        ], b"%PDF")
        result, body = self.call_app("/manage/reports/export/pdf",
                                     "report_code=production_waste_lifecycle")
        self.assertTrue(result["status"].startswith("200"))
        self.assertEqual(body, b"%PDF")
        self.assertEqual(response.call_args.kwargs["output_format"], "pdf")


if __name__ == "__main__":
    unittest.main()
