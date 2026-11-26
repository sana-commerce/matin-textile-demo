"""Reusable report registry and export adapters for SANA management reports."""
from __future__ import annotations

import os
from io import BytesIO
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak,
)

from .recovered_scrap import get_production_waste_lifecycle_report


class ReportError(ValueError):
    """Invalid report code, filter, or export configuration."""


REPORT_REGISTRY = {
    "production_waste_lifecycle": {
        "title": "Production Waste Lifecycle",
        "description": "Measured waste, classification, recovery, reuse, sale and remaining stock value.",
        "filters": {"production_order_id"},
        "generator": get_production_waste_lifecycle_report,
    },
}


def run_report(
    *, organization_id: str, report_code: str, filters: dict[str, Any] | None = None,
) -> dict:
    """Run an organization-scoped report through the shared report registry."""
    definition = REPORT_REGISTRY.get(report_code)
    if definition is None:
        raise ReportError(f"Unknown report code: {report_code}")
    filters = filters or {}
    unknown = set(filters) - definition["filters"]
    if unknown:
        raise ReportError(f"Unsupported report filters: {', '.join(sorted(unknown))}")
    if not organization_id or not isinstance(organization_id, str):
        raise ReportError("A valid organization_id is required.")
    result = definition["generator"](organization_id=organization_id, **filters)
    return {
        "report_code": report_code,
        "title": definition["title"],
        "organization_id": organization_id,
        "filters": filters,
        "data": result,
    }


def _sheets(report: dict) -> dict[str, list[list[Any]]]:
    data = report.get("data") or {}
    summary = data.get("summary") or {}
    operations = data.get("operations") or []
    operation_rows = [[
        "Production order", "Operation", "Title", "Status", "Unit",
        "Measured waste", "Classified", "Unclassified",
    ]]
    disposition_rows = [[
        "Production order", "Operation", "Reference", "Classification",
        "Quantity", "Reason", "Item", "Lot", "Quality", "Currency",
        "Capitalized minor", "Reused quantity", "Sold quantity",
        "Other exit quantity", "On hand", "Reserved", "Available",
        "Remaining carrying value minor", "Valuation status",
    ]]
    event_rows = [[
        "Production order", "Operation", "Disposition reference",
        "Event type", "Quantity", "Reference", "Currency", "Amount minor",
        "Invoice ID", "Journal entry ID",
    ]]
    for op in operations:
        operation_rows.append([
            op.get("production_order_no"), op.get("operation_code"),
            op.get("operation_title"), op.get("operation_status"), op.get("base_unit"),
            op.get("measured_waste_quantity"), op.get("classified_quantity"),
            op.get("unclassified_quantity"),
        ])
        for d in op.get("dispositions") or []:
            disposition_rows.append([
                op.get("production_order_no"), op.get("operation_code"),
                d.get("reference"), d.get("classification"), d.get("quantity"),
                d.get("reason"), d.get("recovered_item_title"), d.get("lot_code"),
                d.get("quality_status"), d.get("currency"),
                d.get("valuation_amount_minor"), d.get("reused_quantity"),
                d.get("sold_quantity"), d.get("other_exit_quantity"),
                d.get("on_hand_quantity"), d.get("reserved_quantity"),
                d.get("available_quantity"), d.get("remaining_carrying_value_minor"),
                d.get("valuation_status"),
            ])
            for event in (d.get("production_reuse") or []) + (d.get("exits") or []):
                event_rows.append([
                    op.get("production_order_no"), op.get("operation_code"),
                    d.get("reference"), event.get("type"), event.get("quantity"),
                    event.get("reference"), event.get("currency"), event.get("amount_minor"),
                    event.get("invoice_id"), event.get("journal_entry_id"),
                ])
    summary_rows = [["Metric", "Value"]]
    summary_rows.extend([[key, value] for key, value in summary.items()])
    for currency, values in (data.get("value_summary_by_currency") or {}).items():
        for key, value in values.items():
            summary_rows.append([f"{currency} / {key}", value])
    return {
        "Summary": summary_rows,
        "Operations": operation_rows,
        "Dispositions": disposition_rows,
        "Events": event_rows,
    }


def export_report_xlsx(report: dict) -> bytes:
    """Export a report to a multi-sheet Excel workbook; returns workbook bytes."""
    if not isinstance(report, dict) or "data" not in report:
        raise ReportError("A report generated by run_report is required.")
    workbook = Workbook()
    workbook.remove(workbook.active)
    for sheet_name, rows in _sheets(report).items():
        sheet = workbook.create_sheet(sheet_name)
        for row in rows:
            sheet.append(row)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="274C77")
        for column in sheet.columns:
            values = [len(str(cell.value or "")) for cell in column]
            width = min(max(max(values, default=10) + 2, 12), 42)
            sheet.column_dimensions[get_column_letter(column[0].column)].width = width
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _pdf_text(value: Any, *, font_name: str, supports_rtl: bool) -> str:
    text = "" if value is None else str(value)
    if any(ord(char) > 127 for char in text):
        if not supports_rtl:
            raise ReportError(
                "Persian/Arabic PDF text requires SANA_REPORT_PDF_FONT to point to a Unicode TTF font."
            )
        try:
            import arabic_reshaper
            from bidi.algorithm import get_display
            text = get_display(arabic_reshaper.reshape(text))
        except ImportError as exc:
            raise ReportError(
                "Install arabic-reshaper and python-bidi for Persian/Arabic PDF text."
            ) from exc
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def export_report_pdf(report: dict, *, font_path: str | None = None) -> bytes:
    """Export a readable landscape PDF; configure a Unicode TTF for Persian/Arabic."""
    if not isinstance(report, dict) or "data" not in report:
        raise ReportError("A report generated by run_report is required.")
    configured_font = font_path or os.getenv("SANA_REPORT_PDF_FONT")
    font_name = "Helvetica"
    supports_rtl = False
    if configured_font:
        path = Path(configured_font)
        if not path.is_file():
            raise ReportError("Configured SANA_REPORT_PDF_FONT file does not exist.")
        font_name = "SanaReportUnicode"
        if font_name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(font_name, str(path)))
        supports_rtl = True

    output = BytesIO()
    doc = SimpleDocTemplate(
        output, pagesize=landscape(A4), rightMargin=12 * mm,
        leftMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name="SanaTitle", parent=styles["Title"], fontName=font_name,
        alignment=TA_LEFT, fontSize=16, leading=20,
    ))
    styles.add(ParagraphStyle(
        name="SanaBody", parent=styles["BodyText"], fontName=font_name,
        fontSize=8, leading=11,
    ))
    styles.add(ParagraphStyle(
        name="SanaCell", parent=styles["BodyText"], fontName=font_name,
        fontSize=6.5, leading=8,
    ))
    story = [Paragraph(_pdf_text(report.get("title", "SANA Report"), font_name=font_name,
                                 supports_rtl=supports_rtl), styles["SanaTitle"]),
             Spacer(1, 5 * mm)]
    data = report.get("data") or {}
    summary = [["Metric", "Value"]]
    summary.extend([[key, value] for key, value in (data.get("summary") or {}).items()])
    for currency, values in (data.get("value_summary_by_currency") or {}).items():
        summary.extend([[f"{currency} / {key}", value] for key, value in values.items()])
    summary_table = Table([
        [Paragraph(_pdf_text(v, font_name=font_name, supports_rtl=supports_rtl),
                   styles["SanaCell"]) for v in row]
        for row in summary
    ], repeatRows=1, hAlign="LEFT")
    summary_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#274C77")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTNAME", (0, 0), (-1, -1), font_name),
        ("PADDING", (0, 0), (-1, -1), 4),
    ]))
    story += [Paragraph("Executive summary", styles["Heading2"]), summary_table,
              Spacer(1, 5 * mm)]
    detail = [["Order", "Operation", "Reference", "Class", "Qty", "Lot",
               "Quality", "Reuse", "Sold", "Other exit", "On hand", "Value left"]]
    for op in data.get("operations") or []:
        for item in op.get("dispositions") or []:
            detail.append([
                op.get("production_order_no"), op.get("operation_code"),
                item.get("reference"), item.get("classification"), item.get("quantity"),
                item.get("lot_code"), item.get("quality_status"),
                item.get("reused_quantity"), item.get("sold_quantity"),
                item.get("other_exit_quantity"), item.get("on_hand_quantity"),
                item.get("remaining_carrying_value_minor"),
            ])
    if len(detail) > 1:
        story.append(Paragraph("Disposition details", styles["Heading2"]))
        table_data = [[Paragraph(_pdf_text(v, font_name=font_name, supports_rtl=supports_rtl),
                                 styles["SanaCell"]) for v in row] for row in detail]
        detail_table = Table(table_data, repeatRows=1, hAlign="LEFT")
        detail_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#274C77")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("FONTNAME", (0, 0), (-1, -1), font_name),
            ("PADDING", (0, 0), (-1, -1), 3),
        ]))
        story.append(detail_table)
    story += [Spacer(1, 4 * mm),
              Paragraph("Generated by SANA reporting engine. Monetary values are minor units and are not combined across currencies.",
                        styles["SanaBody"])]
    doc.build(story)
    return output.getvalue()


def register_report(
    *, code: str, title: str, description: str,
    filters: set[str] | frozenset[str], generator, replace: bool = False,
) -> None:
    """Register an engine report for reuse by every SANA dashboard/export adapter.

    Engine modules may call this during application startup. Filter validation
    remains centralized in run_report; generators receive organization_id and
    only the explicitly declared filter keyword arguments.
    """
    if not isinstance(code, str) or not code or not code.replace("_", "").isalnum():
        raise ReportError("Report code must contain only letters, digits and underscores.")
    if not isinstance(title, str) or not title.strip():
        raise ReportError("A report title is required.")
    if not isinstance(description, str) or not description.strip():
        raise ReportError("A report description is required.")
    if not callable(generator):
        raise ReportError("A callable report generator is required.")
    if not isinstance(filters, (set, frozenset)) or any(
        not isinstance(item, str) or not item.isidentifier() for item in filters
    ):
        raise ReportError("Report filters must be a set of valid keyword names.")
    if code in REPORT_REGISTRY and not replace:
        raise ReportError(f"Report code is already registered: {code}")
    REPORT_REGISTRY[code] = {
        "title": title.strip(),
        "description": description.strip(),
        "filters": frozenset(filters),
        "generator": generator,
    }
