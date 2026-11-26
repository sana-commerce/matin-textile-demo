"""Persian RTL activity-event search screen and permission-aware response adapter."""
from __future__ import annotations

from datetime import datetime
from html import escape

from .events import EventError, search_events
from .security import has_permission


def render_events_page(result: dict, filters: dict, error: str | None = None) -> str:
    def val(key):
        return escape(str(filters.get(key) or ""), quote=True)
    rows = []
    for item in result.get("items", []):
        details = escape(str(item.get("details") or {}))
        rows.append(
            "<tr>"
            f"<td>{escape(item['occurred_at'])}</td>"
            f"<td>{escape(item['actor_type'])} — {escape(item.get('actor_label') or item.get('actor_user_id') or 'سامانه')}</td>"
            f"<td>{escape(item['event_code'])}</td>"
            f"<td>{escape(item['category'])}</td>"
            f"<td>{escape(item['entity_type'] or '')} / {escape(item['entity_id'] or '')}</td>"
            f"<td>{escape(item['outcome'])}</td>"
            f"<td><details><summary>جزئیات</summary><pre>{details}</pre></details></td>"
            "</tr>"
        )
    error_html = f'<p class="error">{escape(error)}</p>' if error else ""
    return f"""
<!doctype html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>رویدادها و ردپای فعالیت‌ها | SANA</title>
<style>
body{{margin:0;background:#f5f7f8;color:#203044;font:14px/1.8 Tahoma,Arial,sans-serif}}
main{{max-width:1440px;margin:auto;padding:18px}}
.panel{{background:white;border:1px solid #e2e7eb;border-radius:14px;padding:16px;margin:14px 0}}
.filters{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;align-items:end}}
label{{display:block;font-weight:bold}} input,select{{width:100%;box-sizing:border-box;padding:9px;border:1px solid #cfd8df;border-radius:8px;font:inherit}}
button{{padding:10px 18px;border:0;border-radius:8px;background:#176e69;color:white;font:inherit;cursor:pointer}}
.table-wrap{{overflow:auto}} table{{border-collapse:collapse;width:100%;min-width:950px;background:white}}
th,td{{padding:9px;text-align:right;border-bottom:1px solid #e7ebee;vertical-align:top}} th{{background:#edf2f4;white-space:nowrap}}
.error{{background:#fff0ee;color:#a52a22;padding:10px;border-radius:8px}}
pre{{white-space:pre-wrap;max-width:320px;overflow-wrap:anywhere}}
small{{color:#637383}} 
@media(max-width:650px){{main{{padding:9px}}.panel{{padding:11px}}}}
</style></head><body><main>
<h1>رویدادها و ردپای فعالیت‌ها</h1>
<p>تاریخچه فعالیت‌های ثبت‌شده در کسب‌وکار فعال؛ نمایش بر اساس مجوز دسترسی شما.</p>
{error_html}
<section class="panel"><h2>جست‌وجو و فیلتر</h2>
<form method="get" action="/manage/events"><div class="filters">
<div><label>از تاریخ و ساعت</label><input type="datetime-local" name="start_at" value="{val('start_at')}"></div>
<div><label>تا تاریخ و ساعت</label><input type="datetime-local" name="end_at" value="{val('end_at')}"></div>
<div><label>کد رویداد</label><input name="event_code" value="{val('event_code')}" placeholder="مثلاً auth.login"></div>
<div><label>دسته</label><input name="category" value="{val('category')}" placeholder="security / sales / inventory"></div>
<div><label>نوع عامل</label><select name="actor_type"><option value="">همه</option>
{''.join(f'<option value="{v}" {"selected" if filters.get("actor_type")==v else ""}>{v}</option>' for v in ("owner","manager","employee","customer","supplier","sales_rep","system","ai_agent","api","integration"))}
</select></div>
<div><label>نتیجه</label><select name="outcome"><option value="">همه</option>
{''.join(f'<option value="{v}" {"selected" if filters.get("outcome")==v else ""}>{v}</option>' for v in ("success","failure","denied","partial"))}
</select></div>
<div><label>نوع موجودیت</label><input name="entity_type" value="{val('entity_type')}" placeholder="invoice / order / customer"></div>
<div><label>شناسه موجودیت</label><input name="entity_id" value="{val('entity_id')}"></div>
<div><label>جست‌وجوی متنی</label><input name="keyword" value="{val('keyword')}"></div>
<div><label>تعداد در صفحه</label><select name="page_size">{''.join(f'<option value="{n}" {"selected" if str(filters.get("page_size",50))==str(n) else ""}>{n}</option>' for n in (25,50,100,200))}</select></div>
<button type="submit">اعمال فیلترها</button>
</div></form></section>
<section class="panel"><h2>نتایج</h2>
<p>تعداد کل: <strong>{result.get('total',0)}</strong> — صفحه {result.get('page',1)} از {result.get('pages',0)}</p>
<div class="table-wrap"><table><thead><tr><th>زمان</th><th>عامل</th><th>رویداد</th><th>دسته</th><th>موجودیت مرتبط</th><th>نتیجه</th><th>اطلاعات تکمیلی</th></tr></thead>
<tbody>{''.join(rows) if rows else '<tr><td colspan="7">رویدادی با این فیلترها پیدا نشد.</td></tr>'}</tbody></table></div>
</section></main></body></html>
"""


def events_response(*, user_id: str, organization_id: str, filters: dict, branch_id: str | None = None):
    if not has_permission(user_id, organization_id, "events.view", branch_id):
        return 403, [("Content-Type", "text/plain; charset=utf-8")], "دسترسی مشاهده رویدادها ندارید.".encode()
    try:
        parsed = dict(filters)
        if branch_id:
            parsed["branch_id"] = branch_id
        for key in ("start_at", "end_at"):
            if parsed.get(key):
                parsed[key] = datetime.fromisoformat(parsed[key])
                if parsed[key].tzinfo is None:
                    # HTML datetime-local is local to the browser; host should
                    # normalize to an offset before passing it when necessary.
                    parsed[key] = parsed[key].astimezone()
        page = int(parsed.pop("page", 1) or 1)
        page_size = int(parsed.get("page_size", 50) or 50)
        parsed["page_size"] = page_size
        allowed = {
            "start_at", "end_at", "event_code", "category", "actor_type",
            "outcome", "entity_type", "entity_id", "keyword", "page_size", "branch_id",
        }
        query = {k: v for k, v in parsed.items() if k in allowed and v not in ("", None)}
        result = search_events(organization_id=organization_id, page=page, **query)
        html = render_events_page(result, filters)
        return 200, [("Content-Type", "text/html; charset=utf-8")], html.encode("utf-8")
    except (EventError, ValueError, TypeError) as exc:
        html = render_events_page({"items": [], "total": 0, "page": 1, "pages": 0},
                                  filters, error=str(exc))
        return 400, [("Content-Type", "text/html; charset=utf-8")], html.encode("utf-8")
