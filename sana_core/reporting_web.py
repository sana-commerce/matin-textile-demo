"""Framework-neutral management dashboard/controller for SANA reports.

The host admin application supplies the authenticated user and active organization.
This module never reads legacy Matin SQLite sessions or accepts organization scope
from untrusted query parameters.
"""
from __future__ import annotations

import html
from typing import Any
from urllib.parse import urlencode

from .reporting import REPORT_REGISTRY, ReportError, run_report, export_report_pdf, export_report_xlsx
from .security import has_permission


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _fmt(value: Any) -> str:
    return _e(value if value is not None else "—")


def _summary_cards(data: dict) -> str:
    labels = {
        "measured_waste_quantity": "ضایعات اندازه‌گیری‌شده",
        "classified_quantity": "ضایعات تعیین‌تکلیف‌شده",
        "unclassified_quantity": "ضایعات تعیین‌تکلیف‌نشده",
        "recoverable_quantity": "قابل‌بازیافت",
        "nonrecoverable_quantity": "غیرقابل‌بازیافت",
        "reused_quantity": "مصرف مجدد",
        "sold_quantity": "فروش ضایعات",
        "other_exit_quantity": "سایر خروج‌ها",
        "on_hand_quantity": "موجودی فعلی",
        "available_quantity": "موجودی قابل‌استفاده",
    }
    summary = data.get("summary") or {}
    cards = []
    for key, label in labels.items():
        if key in summary:
            cards.append(
                f'<article class="metric"><span>{_e(label)}</span>'
                f'<strong>{_fmt(summary[key])}</strong></article>'
            )
    return '<section class="metrics">' + "".join(cards) + "</section>"


def _detail_tables(data: dict) -> str:
    rows = []
    for operation in data.get("operations") or []:
        order = operation.get("production_order_no")
        op = operation.get("operation_code")
        if not operation.get("dispositions"):
            rows.append(
                "<tr>" + "".join(f"<td>{_fmt(v)}</td>" for v in
                (order, op, "—", "ثبت نشده", operation.get("unclassified_quantity"), "—", "—", "—")) + "</tr>"
            )
        for item in operation.get("dispositions") or []:
            rows.append(
                "<tr>" + "".join(f"<td>{_fmt(v)}</td>" for v in (
                    order, op, item.get("reference"), item.get("classification"),
                    item.get("quantity"), item.get("lot_code"), item.get("quality_status"),
                    item.get("remaining_carrying_value_minor"),
                )) + "</tr>"
            )
    headers = ("سفارش تولید", "عملیات", "شناسه تعیین‌تکلیف", "طبقه‌بندی",
               "مقدار", "لات", "کیفیت", "ارزش دفتری باقیمانده (واحد خرد)")
    head = "".join(f"<th>{_e(x)}</th>" for x in headers)
    body = "".join(rows) or '<tr><td colspan="8">برای این فیلتر داده‌ای ثبت نشده است.</td></tr>'
    return (
        '<section class="panel"><h2>جزئیات عملیات و ضایعات</h2><div class="table-wrap">'
        f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'
        "</div></section>"
    )


def render_reports_dashboard(*, report: dict | None = None, selected_code: str = "",
                             production_order_id: str = "", error: str = "") -> str:
    """Render the responsive Persian reports screen; host app supplies auth/layout."""
    options = []
    for code, definition in REPORT_REGISTRY.items():
        selected = " selected" if code == selected_code else ""
        options.append(
            f'<option value="{_e(code)}"{selected}>{_e(definition["title"])}</option>'
        )
    descriptions = "".join(
        f'<li><b>{_e(d["title"])}</b> — {_e(d["description"])}</li>'
        for d in REPORT_REGISTRY.values()
    )
    styles = """
    <style>
    .sana-reports{direction:rtl;color:#203044;font:14px/1.8 Tahoma,Arial,sans-serif}
    .sana-reports .panel{background:#fff;border:1px solid #e2e7eb;border-radius:15px;padding:18px;margin:14px 0}
    .sana-reports .metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0}
    .sana-reports .metric{background:#f3f6f7;border-radius:12px;padding:13px;display:flex;flex-direction:column;gap:7px}
    .sana-reports .metric strong{font-size:21px;color:#176e69;direction:ltr;text-align:right}
    .sana-reports label{display:block;font-weight:bold;margin:8px 0 4px}
    .sana-reports input,.sana-reports select{padding:10px;border:1px solid #cfd8df;border-radius:9px;width:100%;font:inherit}
    .sana-reports .filters{display:grid;grid-template-columns:2fr 2fr auto;gap:12px;align-items:end}
    .sana-reports button,.sana-reports .export{display:inline-block;background:#176e69;color:white;border:0;border-radius:9px;padding:10px 17px;text-decoration:none;font:inherit;cursor:pointer}
    .sana-reports .export{background:#bd9550;color:#14263d;margin:4px}
    .sana-reports .table-wrap{overflow:auto} .sana-reports table{border-collapse:collapse;width:100%;white-space:nowrap}
    .sana-reports th,.sana-reports td{border-bottom:1px solid #e7ebee;padding:9px;text-align:right}
    .sana-reports th{background:#f3f6f7}
    .sana-reports .error{background:#fff0ee;color:#a52a22;padding:10px;border-radius:9px}
    @media(max-width:650px){.sana-reports .filters{grid-template-columns:1fr}}
    </style>
    """
    error_html = f'<p class="error">{_e(error)}</p>' if error else ""
    report_html = ""
    if report:
        data = report.get("data") or {}
        qs = urlencode({"report_code": report["report_code"],
                        "production_order_id": production_order_id})
        report_html = (
            _summary_cards(data)
            + '<section class="panel"><h2>دریافت خروجی گزارش</h2>'
            + f'<a class="export" href="/manage/reports/export/xlsx?{_e(qs)}">دریافت Excel</a>'
            + f'<a class="export" href="/manage/reports/export/pdf?{_e(qs)}">دریافت PDF</a>'
            + "</section>" + _detail_tables(data)
        )
    return (
        styles + '<main class="sana-reports"><h1>گزارش‌های مدیریتی</h1>'
        '<p>گزارش‌ها بر اساس سازمان فعال شما تولید می‌شوند؛ انتخاب سازمان از این صفحه ممکن نیست.</p>'
        + error_html
        + '<section class="panel"><h2>انتخاب گزارش و فیلترها</h2>'
        '<form method="get" action="/manage/reports"><div class="filters">'
        '<div><label for="report_code">نوع گزارش</label><select id="report_code" name="report_code">'
        + "".join(options) + '</select></div>'
        '<div><label for="production_order_id">شماره/شناسه سفارش تولید (اختیاری)</label>'
        f'<input id="production_order_id" name="production_order_id" value="{_e(production_order_id)}" '
        'placeholder="برای مشاهده همه سفارش‌ها خالی بگذارید"></div>'
        '<button type="submit">نمایش گزارش</button></div></form></section>'
        + (report_html if report else
           f'<section class="panel"><h2>گزارش‌های در دسترس</h2><ul>{descriptions}</ul></section>')
        + "</main>"
    )


def reporting_response(*, user_id: str, organization_id: str, report_code: str,
                       filters: dict[str, Any] | None = None, output_format: str = "html") -> tuple[int, list[tuple[str, str]], bytes]:
    """Authorize and build a dashboard or downloadable export response.

    Expected host permissions: reports.view and reports.export. The caller must
    derive user_id/organization_id from its trusted authenticated session.
    """
    if not user_id or not organization_id:
        return 401, [("Content-Type", "text/plain; charset=utf-8")], "ورود معتبر لازم است.".encode()
    if not has_permission(user_id, organization_id, "reports.view"):
        return 403, [("Content-Type", "text/plain; charset=utf-8")], "دسترسی مشاهده گزارش ندارید.".encode()
    filters = filters or {}
    try:
        report = run_report(organization_id=organization_id, report_code=report_code, filters=filters)
        if output_format == "html":
            body = render_reports_dashboard(
                report=report, selected_code=report_code,
                production_order_id=str(filters.get("production_order_id") or ""),
            ).encode("utf-8")
            return 200, [("Content-Type", "text/html; charset=utf-8")], body
        if output_format not in {"xlsx", "pdf"}:
            raise ReportError("فرمت خروجی پشتیبانی نمی‌شود.")
        if not has_permission(user_id, organization_id, "reports.export"):
            return 403, [("Content-Type", "text/plain; charset=utf-8")], "دسترسی دریافت خروجی ندارید.".encode()
        if output_format == "xlsx":
            payload = export_report_xlsx(report)
            return 200, [
                ("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                ("Content-Disposition", f'attachment; filename="{report_code}.xlsx"'),
            ], payload
        payload = export_report_pdf(report)
        return 200, [
            ("Content-Type", "application/pdf"),
            ("Content-Disposition", f'attachment; filename="{report_code}.pdf"'),
        ], payload
    except ReportError as exc:
        return 400, [("Content-Type", "text/plain; charset=utf-8")], str(exc).encode("utf-8")
