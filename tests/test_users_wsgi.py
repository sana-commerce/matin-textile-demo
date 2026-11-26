import io
from sana_core.users_wsgi import create_users_wsgi_app


def test_user_admin_page_requires_trusted_authenticated_context():
    app = create_users_wsgi_app()
    environ = {
        "REQUEST_METHOD": "GET", "PATH_INFO": "/manage/users",
        "wsgi.input": io.BytesIO(b""), "CONTENT_LENGTH": "0",
    }
    captured = {}
    def start_response(status, headers):
        captured["status"] = status
    body = b"".join(app(environ, start_response)).decode("utf-8")
    assert captured["status"].startswith("401")
    assert "وارد سامانه" in body
