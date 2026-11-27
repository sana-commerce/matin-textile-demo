import io
from urllib.parse import urlencode
from unittest.mock import patch

import pytest

from sana_core.access_admin_wsgi import _dt, create_access_wsgi_app
from sana_core.management_wsgi import _form


def test_datetime_local_input_is_normalized_to_utc():
    assert _dt("2026-11-27T12:30").isoformat() == "2026-11-27T12:30:00+00:00"


def test_datetime_with_offset_is_converted_to_utc():
    assert _dt("2026-11-27T15:30+03:00").isoformat() == "2026-11-27T12:30:00+00:00"


def test_invalid_datetime_is_rejected():
    with pytest.raises(ValueError):
        _dt("not-a-date")


def test_form_preserves_multiple_permission_checkbox_values():
    encoded = urlencode([
        ("csrf_token", "token"),
        ("permission_codes", "users.view"),
        ("permission_codes", "reports.view"),
    ])
    form = _form({
        "CONTENT_LENGTH": str(len(encoded.encode())),
        "wsgi.input": io.BytesIO(encoded.encode()),
    })
    assert form["permission_codes"] == "users.view,reports.view"


@patch("sana_core.security.has_permission", return_value=False)
def test_access_admin_page_denies_without_any_access_permission(_denied):
    app = create_access_wsgi_app()
    captured = {}

    def start_response(status, headers):
        captured["status"] = status

    body = b"".join(app({
        "REQUEST_METHOD": "GET",
        "sana.user_id": "user-1",
        "sana.organization_id": "org-1",
        "sana.branch_id": None,
        "sana.csrf_token": "csrf",
        "sana.raw_session": "session",
    }, start_response)).decode()

    assert captured["status"].startswith("403")
    assert "دسترسی رد شد" in body
