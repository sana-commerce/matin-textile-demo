"""Small WSGI mount point for the authenticated SANA management reports UI.

Can run standalone behind a reverse proxy or be mounted inside an existing WSGI host.
The preferred integration is to pass trusted sana.user_id and
sana.organization_id environ values from the host's authenticated middleware.
"""
from __future__ import annotations

from http.cookies import SimpleCookie
from urllib.parse import parse_qs
from wsgiref.util import setup_testing_defaults

from sqlalchemy import select

from .config import settings
from .db import session_scope
from .models import Membership, Organization
from .reporting import REPORT_REGISTRY
from .reporting_web import reporting_response, render_reports_dashboard
from .events_web import events_response
from .security import resolve_session


def _response(start_response, status: int, headers: list[tuple[str, str]], body: bytes):
    phrases = {200: "OK", 302: "Found", 400: "Bad Request",
               401: "Unauthorized", 403: "Forbidden", 404: "Not Found"}
    common = [("X-Content-Type-Options", "nosniff"),
              ("Cache-Control", "no-store"),
              ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")]
    start_response(f"{status} {phrases.get(status, 'Error')}", headers + common + [
        ("Content-Length", str(len(body))),
    ])
    return [body]


def _cookie_value(environ, name: str) -> str | None:
    cookie = SimpleCookie()
    try:
        cookie.load(environ.get("HTTP_COOKIE", ""))
        morsel = cookie.get(name)
        return morsel.value if morsel else None
    except Exception:
        return None


def _identity(environ) -> tuple[str | None, str | None]:
    """Resolve identity from trusted host context or persistent SANA session."""
    user_id = environ.get("sana.user_id")
    organization_id = environ.get("sana.organization_id")
    if user_id:
        return str(user_id), str(organization_id) if organization_id else None

    raw = _cookie_value(environ, settings().session_cookie_name)
    user_id = resolve_session(raw or "") if raw else None
    if not user_id:
        return None, None
    with session_scope() as db:
        memberships = db.execute(
            select(Organization.id).join(
                Membership, Membership.organization_id == Organization.id
            ).where(
                Membership.user_id == user_id,
                Membership.is_active.is_(True),
                Organization.is_active.is_(True),
            ).distinct()
        ).scalars().all()
    if len(memberships) == 1:
        return user_id, memberships[0]
    # Multi-organization users must use the authenticated host's active context.
    return user_id, None


def create_reports_wsgi_app():
    """Return a WSGI callable for /manage/reports and XLSX/PDF exports."""
    def application(environ, start_response):
        setup_testing_defaults(environ)
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/")
        if path not in {
            "/manage/reports", "/manage/reports/export/xlsx",
            "/manage/reports/export/pdf", "/manage/events",
        }:
            return _response(start_response, 404,
                [("Content-Type", "text/plain; charset=utf-8")], "یافت نشد.".encode("utf-8"))

        if method != "GET":
            return _response(start_response, 400,
                [("Content-Type", "text/plain; charset=utf-8")],
                "این مسیر فقط درخواست مشاهده (GET) می‌پذیرد.".encode("utf-8"))

        user_id, organization_id = _identity(environ)
        if not user_id:
            return _response(start_response, 401,
                [("Content-Type", "text/plain; charset=utf-8")],
                "برای مشاهده گزارش ابتدا وارد سامانه شوید.".encode("utf-8"))
        if not organization_id:
            return _response(start_response, 400,
                [("Content-Type", "text/html; charset=utf-8")],
                ("<main dir='rtl'><h1>انتخاب کسب‌وکار</h1>"
                 "<p>حساب شما به چند کسب‌وکار متصل است. میزبان مدیریتی باید "
                 "سازمان فعال را در زمینه امن درخواست (sana.organization_id) تعیین کند؛ "
                 "شناسه سازمان از پارامترهای مرورگر پذیرفته نمی‌شود.</p></main>").encode("utf-8"))

        params = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
        if path == "/manage/events":
            event_filters = {key: values[0] for key, values in params.items() if values}
            status, headers, body = events_response(
                user_id=user_id, organization_id=organization_id,
                filters=event_filters, branch_id=environ.get("sana.branch_id"),
            )
            return _response(start_response, status, headers, body)

        report_code = (params.get("report_code") or ["production_waste_lifecycle"])[0]
        production_order_id = (params.get("production_order_id") or [""])[0].strip()
        filters = {"production_order_id": production_order_id} if production_order_id else {}
        output_format = "xlsx" if path.endswith("/xlsx") else (
            "pdf" if path.endswith("/pdf") else "html"
        )

        if output_format == "html" and report_code not in REPORT_REGISTRY:
            body = render_reports_dashboard(
                selected_code="", error=f"گزارش ناشناخته: {report_code}",
            ).encode("utf-8")
            return _response(start_response, 400,
                [("Content-Type", "text/html; charset=utf-8")], body)

        status, headers, body = reporting_response(
            user_id=user_id, organization_id=organization_id,
            report_code=report_code, filters=filters, output_format=output_format,
        )
        return _response(start_response, status, headers, body)

    return application
