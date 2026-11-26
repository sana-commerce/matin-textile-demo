import io
from unittest.mock import patch
from urllib.parse import urlencode

from sana_core.password_wsgi import create_password_reset_wsgi_app
from sana_core.user_security import PasswordRecoveryError


def test_invalid_sms_recovery_code_renders_validation_error_without_crashing():
    body = urlencode({"code": "12345678", "new_password": "a-new-secure-password-123"})
    environ = {
        "REQUEST_METHOD": "POST",
        "PATH_INFO": "/manage/password/reset",
        "QUERY_STRING": "",
        "REMOTE_ADDR": "127.0.0.1",
        "HTTP_USER_AGENT": "test",
        "wsgi.input": io.BytesIO(body.encode()),
        "CONTENT_LENGTH": str(len(body.encode())),
    }
    captured = {}

    def start_response(status, headers):
        captured["status"] = status

    with patch("sana_core.security.login_is_throttled", return_value=False), \
         patch("sana_core.security.record_failed_login"), \
         patch("sana_core.user_security.consume_password_reset",
               side_effect=PasswordRecoveryError("کد بازیابی نامعتبر است.")):
        app = create_password_reset_wsgi_app()
        response = b"".join(app(environ, start_response)).decode("utf-8")

    assert captured["status"].startswith("200")
    assert "کد بازیابی نامعتبر است" in response
    assert 'value="12345678"' in response
