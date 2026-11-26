import io
from types import SimpleNamespace
from unittest.mock import patch

from sana_core.management_wsgi import create_management_wsgi_app


@patch("sana_core.management_wsgi.get_session_context", return_value=None)
@patch("sana_core.management_wsgi.settings", return_value=SimpleNamespace(
    session_cookie_name="sana_session", session_cookie_secure=True
))
@patch("sana_core.management_wsgi.login_is_throttled", return_value=True)
def test_login_throttle_returns_429_and_retry_after(_throttled, _settings, _context):
    app = create_management_wsgi_app()
    captured = {}
    body = "csrf_token=csrf-value&username=manager&password=not-used"
    environ = {
        "REQUEST_METHOD": "POST", "PATH_INFO": "/manage/login", "QUERY_STRING": "",
        "SERVER_NAME": "localhost", "SERVER_PORT": "8000", "wsgi.url_scheme": "https",
        "wsgi.input": io.BytesIO(body.encode()), "CONTENT_LENGTH": str(len(body)),
        "HTTP_COOKIE": "sana_session_csrf=csrf-value",
        "REMOTE_ADDR": "192.0.2.1",
    }

    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = headers

    response = b"".join(app(environ, start_response)).decode()
    assert captured["status"].startswith("429")
    assert ("Retry-After", "900") in captured["headers"]
    assert "۱۵ دقیقه" in response
