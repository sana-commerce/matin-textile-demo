import io
import re
import unittest
from http.cookies import SimpleCookie
from urllib.parse import urlencode
from unittest.mock import MagicMock
from types import SimpleNamespace
from unittest.mock import patch

from sana_core.management_wsgi import _dashboard, create_management_wsgi_app


class ManagementShellTests(unittest.TestCase):
    def call_app(self, path="/manage/login", method="GET", cookie="", body="", origin=""):
        app = create_management_wsgi_app()
        environ = {
            "REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "",
            "SERVER_NAME": "localhost", "SERVER_PORT": "8000", "HTTP_HOST": "localhost:8000", "HTTP_ORIGIN": origin,
            "wsgi.url_scheme": "https", "wsgi.input": io.BytesIO(body.encode()),
            "CONTENT_LENGTH": str(len(body.encode())), "HTTP_COOKIE": cookie,
        }
        captured = {}
        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = headers
        response = b"".join(app(environ, start_response))
        return captured, response.decode("utf-8")

    @patch("sana_core.management_wsgi.get_session_context", return_value=None)
    @patch("sana_core.management_wsgi.settings", return_value=SimpleNamespace(
        session_cookie_name="sana_session", session_cookie_secure=True
    ))
    def test_login_page_issues_double_submit_csrf_cookie(self, _settings, _context):
        result, body = self.call_app()
        self.assertTrue(result["status"].startswith("200"))
        self.assertIn('name="csrf_token"', body)
        cookies = [v for k, v in result["headers"] if k == "Set-Cookie"]
        self.assertEqual(len(cookies), 1)
        self.assertIn("sana_session_csrf=", cookies[0])
        self.assertIn("Secure", cookies[0])
        self.assertIn("SameSite=Lax", cookies[0])

    @patch("sana_core.management_wsgi.get_session_context", return_value=None)
    @patch("sana_core.management_wsgi.settings", return_value=SimpleNamespace(
        session_cookie_name="sana_session", session_cookie_secure=True
    ))
    def test_management_dashboard_requires_persistent_session(self, _settings, _context):
        result, _ = self.call_app(path="/manage")
        self.assertTrue(result["status"].startswith("302"))
        self.assertIn(("Location", "/manage/login"), result["headers"])

    @patch("sana_core.management_wsgi.has_permission", return_value=True)
    def test_dashboard_escapes_business_name_and_carries_csrf(self, _permission):
        page = _dashboard(
            "user-1", "org-1", None, "<script>alert(1)</script>",
            "شعبه مرکزی", "csrf-value",
        )
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn('name="csrf_token" value="csrf-value"', page)
        self.assertIn("/manage/reports", page)
        self.assertIn("/manage/events", page)
        self.assertIn('href="/manage/access"', page)
        self.assertIn('class="mobile-nav"', page)
        self.assertIn('aria-label="میانبرهای پنل"', page)
        self.assertIn("env(safe-area-inset-bottom)", page)
        self.assertIn('href="#main-content"', page)

    @patch("sana_core.management_wsgi.has_permission", return_value=False)
    def test_mobile_navigation_does_not_advertise_unavailable_modules(self, _permission):
        page = _dashboard("user-2", "org-2", None, "Business", "", "csrf")
        nav = page.split('<nav class="mobile-nav"', 1)[1].split("</nav>", 1)[0]
        self.assertIn('href="/manage"', nav)
        self.assertIn('href="/manage/select"', nav)
        self.assertNotIn('href="/manage/users"', nav)
        self.assertNotIn('href="/manage/events"', nav)
        self.assertNotIn('href="/manage/access"', page)





    @patch("sana_core.management_wsgi.record_failed_login")
    @patch("sana_core.management_wsgi.session_scope")
    @patch("sana_core.management_wsgi.login_is_throttled", return_value=False)
    @patch("sana_core.management_wsgi.get_session_context", return_value=None)
    @patch("sana_core.management_wsgi.settings", return_value=SimpleNamespace(
        session_cookie_name="sana_session", session_cookie_secure=True
    ))
    def test_login_post_accepts_same_origin_when_csrf_cookie_is_not_sent(
        self, _settings, _context, _throttled, session_scope, _record_failure
    ):
        db = MagicMock()
        db.scalar.return_value = None
        session_scope.return_value.__enter__.return_value = db
        get_result, get_body = self.call_app()
        token = re.search(r'name="csrf_token" value="([^"]+)"', get_body).group(1)
        post_body = urlencode({"csrf_token": token, "username": "owner", "password": "not-the-password"})
        result, body = self.call_app(method="POST", body=post_body, origin="https://localhost:8000")
        self.assertTrue(result["status"].startswith("401"))
        self.assertIn("نام کاربری یا گذرواژه صحیح نیست", body)
        self.assertNotIn("درخواست معتبر نیست", body)

    @patch("sana_core.management_wsgi.get_session_context", return_value=None)
    @patch("sana_core.management_wsgi.settings", return_value=SimpleNamespace(
        session_cookie_name="sana_session", session_cookie_secure=True
    ))
    def test_login_post_rejects_cross_origin_without_csrf_cookie(self, _settings, _context):
        _, get_body = self.call_app()
        token = re.search(r'name="csrf_token" value="([^"]+)"', get_body).group(1)
        post_body = urlencode({"csrf_token": token, "username": "owner", "password": "not-the-password"})
        result, body = self.call_app(method="POST", body=post_body, origin="https://attacker.example")
        self.assertTrue(result["status"].startswith("400"))
        self.assertIn("درخواست معتبر نیست", body)

    @patch("sana_core.management_wsgi.record_failed_login")
    @patch("sana_core.management_wsgi.session_scope")
    @patch("sana_core.management_wsgi.login_is_throttled", return_value=False)
    @patch("sana_core.management_wsgi.get_session_context", return_value=None)
    @patch("sana_core.management_wsgi.settings", return_value=SimpleNamespace(
        session_cookie_name="sana_session", session_cookie_secure=True
    ))
    def test_login_post_round_trips_csrf_cookie_and_reaches_credentials_check(
        self, _settings, _context, _throttled, session_scope, _record_failure
    ):
        db = MagicMock()
        db.scalar.return_value = None
        session_scope.return_value.__enter__.return_value = db

        get_result, get_body = self.call_app()
        self.assertTrue(get_result["status"].startswith("200"))
        match = re.search(r'name="csrf_token" value="([^"]+)"', get_body)
        self.assertIsNotNone(match)
        token = match.group(1)

        cookie_header = next(
            value for key, value in get_result["headers"] if key == "Set-Cookie"
        )
        jar = SimpleCookie()
        jar.load(cookie_header)
        csrf_cookie = jar["sana_session_csrf"].value
        self.assertEqual(csrf_cookie, token)

        post_body = urlencode({
            "csrf_token": token,
            "username": "owner",
            "password": "not-the-password",
        })
        post_result, post_html = self.call_app(
            method="POST",
            cookie=f"sana_session_csrf={csrf_cookie}",
            body=post_body,
        )
        self.assertTrue(post_result["status"].startswith("401"))
        self.assertIn("نام کاربری یا گذرواژه صحیح نیست", post_html)
        self.assertNotIn("درخواست معتبر نیست", post_html)

    @patch("sana_core.db.database_health", return_value=True)
    @patch("sana_core.management_wsgi.get_session_context", return_value=None)
    def test_health_endpoint_checks_database_without_authentication(self, _context, _health):
        result, body = self.call_app(path="/healthz")
        self.assertTrue(result["status"].startswith("200"))
        self.assertEqual(body, "ok")
        _health.assert_called_once()


if __name__ == "__main__":
    unittest.main()
