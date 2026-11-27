"""Persistent-session SANA management shell.

This is the first host-level admin application. It deliberately does not mount the
legacy Matin SQLite app. Authentication, active organization and branch are resolved
from SANA's persistent PostgreSQL session and membership records.
"""
from __future__ import annotations

import html
import secrets
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit
from wsgiref.util import setup_testing_defaults

from sqlalchemy import select

from .config import settings
from .db import session_scope
from .models import Branch, Membership, Organization, User
from .security import (
    create_session, get_session_context, has_permission, revoke_session,
    set_session_context, verify_csrf, verify_password,
    login_is_throttled, record_failed_login, clear_login_failures,
)
from .reporting_wsgi import create_reports_wsgi_app
from .user_security import requires_password_change
from .identity_bootstrap import IdentityBootstrapError, ensure_identity_for_user

_reports_app = create_reports_wsgi_app()


def _e(value):
    return html.escape("" if value is None else str(value), quote=True)


def _cookie(environ, name):
    jar = SimpleCookie()
    try:
        jar.load(environ.get("HTTP_COOKIE", ""))
        item = jar.get(name)
        return item.value if item else None
    except Exception:
        return None

def _same_origin_request(environ):
    """Accept a browser's same-origin form POST if its CSRF cookie was not sent.

    Origin is browser-controlled and cannot be set by an ordinary cross-site HTML
    form. Referer is a fallback for clients that omit Origin. Never trust a
    forwarded host supplied by the client; compare against the request Host.
    """
    source = environ.get("HTTP_ORIGIN") or environ.get("HTTP_REFERER") or ""
    try:
        parsed = urlsplit(source)
        request_host = (environ.get("HTTP_HOST") or environ.get("SERVER_NAME", "")).lower()
        if not environ.get("HTTP_HOST") and environ.get("SERVER_PORT") and environ.get("SERVER_PORT") not in {"80", "443"}:
            request_host = f"{request_host}:{environ['SERVER_PORT']}"
        return parsed.scheme == "https" and parsed.netloc.lower() == request_host and bool(request_host)
    except (TypeError, ValueError):
        return False



def _reply(start_response, status, body, headers=None):
    phrases = {200: "OK", 302: "Found", 400: "Bad Request", 401: "Unauthorized", 429: "Too Many Requests",
               403: "Forbidden", 404: "Not Found"}
    base = [
        ("Content-Type", "text/html; charset=utf-8"),
        ("X-Content-Type-Options", "nosniff"),
        ("Referrer-Policy", "same-origin"),
        ("Cache-Control", "no-store"),
        ("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"),
    ]
    start_response(f"{status} {phrases.get(status, 'Error')}", base + (headers or []) + [
        ("Content-Length", str(len(body.encode("utf-8"))))
    ])
    return [body.encode("utf-8")]


def _page(title, content):
    return f"""<!doctype html><html lang="fa" dir="rtl"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(title)} | SANA</title>
<style>
:root{{--ink:#1d3043;--muted:#66788a;--line:#e3e9ed;--paper:#fff;--canvas:#f3f6f7;--teal:#176e69;--gold:#bd9550}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--canvas);color:var(--ink);font:14px/1.85 Tahoma,Arial,sans-serif}}
a{{color:var(--teal);text-decoration:none}}button,.button{{border:0;border-radius:9px;background:var(--teal);color:white;padding:10px 16px;font:inherit;cursor:pointer}}
input,select{{width:100%;padding:11px;border:1px solid #cbd5dc;border-radius:9px;background:white;font:inherit}}
label{{display:block;font-weight:bold;margin:8px 0 4px}}.wrap{{max-width:1440px;margin:auto;padding:20px}}
.card{{background:var(--paper);border:1px solid var(--line);border-radius:15px;padding:18px;margin:14px 0}}
.brand{{display:flex;align-items:center;gap:12px}}.mark{{width:42px;height:42px;border-radius:13px;background:#176e69;color:white;display:grid;place-items:center;font-weight:bold;font-size:20px}}
.muted{{color:var(--muted)}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}}
.menu{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px}}
.menu a,.menu .disabled{{display:block;padding:13px;border:1px solid var(--line);border-radius:11px;background:white}}
.menu .disabled{{color:#8a98a5;background:#f7f8f9}}.top{{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}}
.error{{background:#fff0ee;color:#9f2e26;padding:10px;border-radius:9px}}
.metric{{font-size:22px;font-weight:bold;color:var(--teal)}}.small{{font-size:12px;color:var(--muted)}}
:focus-visible{{outline:3px solid var(--gold);outline-offset:3px}}
.skip{{position:absolute;top:-80px;right:12px;background:#fff;padding:8px 12px;border-radius:8px;z-index:20}}
.skip:focus{{top:8px}}
.mobile-nav{{display:none}}
.menu a{{transition:transform .15s ease,border-color .15s ease,box-shadow .15s ease}}
.menu a:hover{{transform:translateY(-2px);border-color:var(--teal);box-shadow:0 5px 18px #173b4512}}
@media(max-width:760px){{
 .wrap{{padding:10px 10px calc(82px + env(safe-area-inset-bottom))}}
 .card{{padding:13px;border-radius:12px}}
 .top{{align-items:flex-start}}
 .top form{{width:100%}}.top form button{{width:100%}}
 .grid{{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}}
 .metric{{font-size:18px}}
 .menu{{grid-template-columns:1fr}}
 .menu a{{padding:15px;min-height:64px}}
 .mobile-nav{{position:fixed;display:grid;grid-template-columns:repeat(4,1fr);gap:4px;bottom:0;right:0;left:0;z-index:15;padding:8px 8px calc(8px + env(safe-area-inset-bottom));background:#ffffffed;backdrop-filter:blur(12px);border-top:1px solid var(--line)}}
 .mobile-nav a{{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;min-height:48px;border-radius:9px;font-size:11px;color:var(--ink)}}
 .mobile-nav a span:first-child{{font-size:18px;line-height:1.2}}
}}
@media(min-width:761px) and (max-width:1024px){{
 .wrap{{padding:14px}}.menu{{grid-template-columns:repeat(2,minmax(0,1fr))}}
}}
@media(prefers-reduced-motion:reduce){{*,*::before,*::after{{scroll-behavior:auto!important;transition:none!important}}}}
</style></head><body><a class="skip" href="#main-content">رفتن به محتوای اصلی</a><main id="main-content" class="wrap">{content}</main></body></html>"""


def _csrf_token():
    return secrets.token_urlsafe(32)


def _csrf_cookie(value):
    cfg = settings()
    return f"{cfg.session_cookie_name}_csrf={value}; Path=/; SameSite=Lax" + ("; Secure" if cfg.session_cookie_secure else "")


def _session_cookies(raw, csrf):
    cfg = settings()
    secure = "; Secure" if cfg.session_cookie_secure else ""
    return [
        ("Set-Cookie", f"{cfg.session_cookie_name}={raw}; Path=/; HttpOnly; SameSite=Lax{secure}"),
        ("Set-Cookie", f"{cfg.session_cookie_name}_csrf={csrf}; Path=/; SameSite=Lax{secure}"),
    ]


def _clear_cookies():
    cfg = settings()
    secure = "; Secure" if cfg.session_cookie_secure else ""
    return [
        ("Set-Cookie", f"{cfg.session_cookie_name}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0{secure}"),
        ("Set-Cookie", f"{cfg.session_cookie_name}_csrf=; Path=/; SameSite=Lax; Max-Age=0{secure}"),
    ]


def _form(environ):
    try:
        length = min(int(environ.get("CONTENT_LENGTH") or 0), 16384)
        raw = environ["wsgi.input"].read(length).decode("utf-8")
        return {
            key: (",".join(values) if key == "permission_codes" else values[0])
            for key, values in parse_qs(raw, keep_blank_values=True).items() if values
        }
    except (ValueError, UnicodeDecodeError, KeyError):
        return {}


def _login_page(csrf, error=""):
    err = f'<p class="error">{_e(error)}</p>' if error else ""
    content = f"""
<section class="card" style="max-width:460px;margin:8vh auto">
<div class="brand"><div class="mark">S</div><div><h1 style="margin:0">SANA</h1><div class="muted">درگاه مدیریت یکپارچه کسب‌وکار</div></div></div>
{err}<form method="post" action="/manage/login">
<input type="hidden" name="csrf_token" value="{_e(csrf)}">
<label>نام کاربری</label><input name="username" autocomplete="username" required maxlength="100">
<label>گذرواژه</label><input type="password" name="password" autocomplete="current-password" required>
<p class="small">ورود از طریق حساب کاربری پایدار SANA انجام می‌شود.</p>
<button type="submit">ورود به سامانه</button></form></section>"""
    return _page("ورود مدیران", content)


def _organizations(user_id):
    with session_scope() as db:
        rows = db.execute(select(
            Organization.id, Organization.display_name, Organization.code,
            Membership.branch_id
        ).join(Membership, Membership.organization_id == Organization.id).where(
            Membership.user_id == user_id, Membership.is_active.is_(True),
            Organization.is_active.is_(True),
        ).distinct()).all()
    result = {}
    for org_id, name, code, branch_id in rows:
        item = result.setdefault(org_id, {"id": org_id, "name": name, "code": code, "all": False, "branches": set()})
        if branch_id is None:
            item["all"] = True
        else:
            item["branches"].add(branch_id)
    return list(result.values())


def _branches(user_id, organization_id):
    with session_scope() as db:
        global_access = db.scalar(select(Membership.id).where(
            Membership.user_id == user_id, Membership.organization_id == organization_id,
            Membership.is_active.is_(True), Membership.branch_id.is_(None),
        ).limit(1))
        stmt = select(Branch.id, Branch.name, Branch.code).where(
            Branch.organization_id == organization_id, Branch.is_active.is_(True)
        )
        if not global_access:
            stmt = stmt.join(Membership, Membership.branch_id == Branch.id).where(
                Membership.user_id == user_id, Membership.organization_id == organization_id,
                Membership.is_active.is_(True),
            )
        return db.execute(stmt.order_by(Branch.name)).all(), bool(global_access)


def _select_page(user_id, csrf, error=""):
    orgs = _organizations(user_id)
    options = "".join(
        f'<option value="{_e(x["id"])}">{_e(x["name"])} ({_e(x["code"])})</option>'
        for x in orgs
    )
    err = f'<p class="error">{_e(error)}</p>' if error else ""
    content = f"""<section class="card" style="max-width:680px;margin:6vh auto">
<div class="brand"><div class="mark">S</div><div><h1 style="margin:0">انتخاب محیط کاری</h1><div class="muted">کسب‌وکار و شعبه‌ای را که مجاز به استفاده از آن هستید انتخاب کنید.</div></div></div>
{err}<form method="post" action="/manage/select">
<input type="hidden" name="csrf_token" value="{_e(csrf)}">
<label>کسب‌وکار</label><select name="organization_id" required>{options}</select>
<label>شعبه</label><select name="branch_id"><option value="">همه شعب (در صورت داشتن مجوز)</option></select>
<p class="small">پس از انتخاب کسب‌وکار، شعبه‌های مجاز در مرحله بعد کنترل می‌شوند. انتخاب شعبه از محدوده عضویت شما فراتر نخواهد رفت.</p>
<button type="submit">ورود به پنل مدیریت</button></form></section>
<script>
const org=document.querySelector('[name=organization_id]'), branch=document.querySelector('[name=branch_id]');
async function loadBranches(){{branch.innerHTML='<option value="">در حال بارگذاری...</option>';try{{const r=await fetch('/manage/branches?organization_id='+encodeURIComponent(org.value),{{headers:{{'Accept':'application/json'}}}});const d=await r.json();branch.innerHTML='';if(d.all)branch.add(new Option('همه شعب',''));for(const b of d.branches)branch.add(new Option(b.name,b.id));}}catch(e){{branch.innerHTML='<option value="">انتخاب در مرحله بعد بررسی می‌شود</option>';}}}}
org.addEventListener('change',loadBranches);if(org.value)loadBranches();
</script>"""
    return _page("انتخاب کسب‌وکار", content)


def _dashboard(user_id, organization_id, branch_id, org_name, branch_name, csrf_token):
    modules = [
        ("reports.view", "گزارش‌های مدیریتی", "/manage/reports", "گزارش‌ها و خروجی Excel/PDF"),
        ("events.view", "رویدادها و سوابق فعالیت", "/manage/events", "ردپای فعالیت کاربران و سامانه"),
        ("users.view", "مدیریت کاربران", "/manage/users", "اعضا، نقش‌ها و محدوده دسترسی"),
    ]
    cards = []
    for permission, title, href, description in modules:
        permission_scope = branch_id if permission in {"events.view", "users.view"} else None
        if has_permission(user_id, organization_id, permission, permission_scope) or (
            permission == "users.view" and has_permission(user_id, organization_id, "users.manage", branch_id)
        ):
            cards.append(f'<a href="{href}"><b>{_e(title)}</b><div class="small">{_e(description)}</div></a>')
    if not cards:
        cards.append('<div class="disabled">هنوز ماژول فعالی برای نقش شما در این محیط تعریف نشده است.</div>')
    access_available = any(has_permission(user_id, organization_id, code, branch_id) for code in (
        "access.roles.assign", "access.delegations.create",
        "access.delegations.approve", "access.delegations.manage", "access.audit.view",
    ))
    if access_available:
        cards.append('<a href="/manage/access"><b>نقش‌ها و تفویض اختیار</b><div class="small">واگذاری نقش، تأیید تفویض و ممیزی دسترسی</div></a>')
    mobile_links = ['<a href="/manage" aria-label="داشبورد"><span>⌂</span><span>خانه</span></a>']
    if has_permission(user_id, organization_id, "users.view", branch_id) or has_permission(user_id, organization_id, "users.manage", branch_id):
        mobile_links.append('<a href="/manage/users" aria-label="مدیریت کاربران"><span>♙</span><span>کاربران</span></a>')
    if has_permission(user_id, organization_id, "events.view", branch_id):
        mobile_links.append('<a href="/manage/events" aria-label="رویدادها"><span>◷</span><span>رویدادها</span></a>')
    if access_available:
        mobile_links.append('<a href="/manage/access" aria-label="مدیریت دسترسی"><span>♧</span><span>دسترسی</span></a>')
    mobile_links.append('<a href="/manage/select" aria-label="تغییر محیط"><span>⇄</span><span>محیط</span></a>')
    branch_label = branch_name or "همه شعب مجاز"
    content = f"""
<header class="top card"><div class="brand"><div class="mark">S</div><div><h1 style="margin:0">SANA | پنل مدیریت</h1><div class="muted">محیط یکپارچه مدیریت کسب‌وکار</div></div></div>
<form method="post" action="/manage/logout"><input type="hidden" name="csrf_token" value="{_e(csrf_token)}"><button>خروج امن</button></form></header>
<section class="card"><div class="top"><div><div class="small">محیط فعال</div><h2 style="margin:2px 0">{_e(org_name)}</h2><div class="muted">شعبه: {_e(branch_label)}</div></div><a class="button" href="/manage/select">تغییر کسب‌وکار / شعبه</a></div></section>
<section class="grid"><div class="card"><div class="small">وضعیت نشست</div><div class="metric">فعال</div><div class="small">ورود پایدار SANA</div></div><div class="card"><div class="small">محدوده دسترسی</div><div class="metric">محدود و کنترل‌شده</div><div class="small">بر اساس عضویت و نقش</div></div></section>
<section class="card"><h2>ماژول‌های در دسترس</h2><nav class="menu">{''.join(cards)}</nav></section>
<section class="card"><h2>ساختار پنل در حال توسعه</h2><p class="muted">ماژول‌های فروش، مشتریان، خرید، انبار، تولید، مالی و خزانه‌داری در همین پوسته یکپارچه قرار خواهند گرفت. تا زمان اتصال هر ماژول، مسیر عملیاتی آن فعال نمایش داده نمی‌شود.</p></section>
<nav class="mobile-nav" aria-label="میانبرهای پنل">{''.join(mobile_links)}</nav>"""
    return _page("داشبورد مدیریت", content)



def create_management_wsgi_app():
    """Create the persistent-auth management shell and mount reports/events."""
    def application(environ, start_response):
        setup_testing_defaults(environ)
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/")
        if path == "/manage/":
            path = "/manage"
        if path == "/healthz":
            try:
                from .db import database_health
                database_health()
            except Exception:
                start_response("503 Service Unavailable", [
                    ("Content-Type", "text/plain; charset=utf-8"),
                    ("Cache-Control", "no-store"),
                ])
                return [b"unhealthy"]
            start_response("200 OK", [
                ("Content-Type", "text/plain; charset=utf-8"),
                ("Cache-Control", "no-store"),
            ])
            return [b"ok"]

        cfg = settings()
        raw = _cookie(environ, cfg.session_cookie_name)
        csrf_cookie = _cookie(environ, cfg.session_cookie_name + "_csrf")
        context = get_session_context(raw or "") if raw else None
        user_id = context.get("user_id") if context else None

        if path in {"/manage/login", "/manage/"} and not user_id:
            if method == "POST" and path == "/manage/login":
                form = _form(environ)
                cookie_token_valid = bool(
                    csrf_cookie and secrets.compare_digest(csrf_cookie, form.get("csrf_token", ""))
                )
                if not cookie_token_valid and not _same_origin_request(environ):
                    fresh = _csrf_token()
                    return _reply(start_response, 400, _login_page(fresh, "درخواست معتبر نیست؛ صفحه را تازه‌سازی کنید."), [("Set-Cookie", _csrf_cookie(fresh))])
                username, password = form.get("username", "").strip(), form.get("password", "")
                ip_address = environ.get("REMOTE_ADDR")
                if login_is_throttled(username, ip_address):
                    fresh = _csrf_token()
                    return _reply(
                        start_response, 429,
                        _login_page(fresh, "تعداد تلاش‌های ورود بیش از حد مجاز است. ۱۵ دقیقه دیگر دوباره تلاش کنید."),
                        [("Set-Cookie", _csrf_cookie(fresh)), ("Retry-After", "900")],
                    )
                with session_scope() as db:
                    user = db.scalar(select(User).where(User.username == username, User.is_active.is_(True)))
                    valid = bool(user and verify_password(password, user.password_hash))
                    uid = user.id if valid else None
                if not valid:
                    record_failed_login(username, ip_address, environ.get("HTTP_USER_AGENT"))
                    fresh = _csrf_token()
                    return _reply(start_response, 401, _login_page(fresh, "نام کاربری یا گذرواژه صحیح نیست."), [("Set-Cookie", _csrf_cookie(fresh))])
                try:
                    # Canonical identity and all legacy memberships must be
                    # provisioned before a persistent session can be issued.
                    ensure_identity_for_user(uid)
                except IdentityBootstrapError:
                    fresh = _csrf_token()
                    return _reply(
                        start_response, 403,
                        _login_page(fresh, "اتصال هویت این حساب نیازمند بررسی مدیر سامانه است."),
                        [("Set-Cookie", _csrf_cookie(fresh))],
                    )
                clear_login_failures(username, ip_address)
                raw_token, csrf_token = create_session(
                    uid, ip_address=environ.get("REMOTE_ADDR"),
                    user_agent=environ.get("HTTP_USER_AGENT"),
                )
                orgs = _organizations(uid)
                if not orgs:
                    revoke_session(raw_token)
                    return _reply(start_response, 403, _login_page(_csrf_token(), "برای این حساب عضویت فعال در کسب‌وکاری ثبت نشده است."))
                next_path = "/manage/password/change" if requires_password_change(uid) else "/manage/select"
                headers = _session_cookies(raw_token, csrf_token) + [("Location", next_path)]
                start_response("302 Found", headers)
                return [b""]
            fresh = _csrf_token()
            return _reply(start_response, 200, _login_page(fresh), [("Set-Cookie", _csrf_cookie(fresh))])

        if path == "/manage/login" and user_id:
            start_response("302 Found", [("Location", "/manage/select")])
            return [b""]

        if path == "/manage/password/reset":
            from .password_wsgi import create_password_reset_wsgi_app
            return create_password_reset_wsgi_app()(environ, start_response)

        if path == "/manage/logout":
            form = _form(environ) if method == "POST" else {}
            if method != "POST" or not csrf_cookie or not secrets.compare_digest(csrf_cookie, form.get("csrf_token", "")) or not verify_csrf(raw or "", form.get("csrf_token", "")):
                return _reply(start_response, 403, _page("درخواست نامعتبر", "<section class='card'>درخواست خروج معتبر نیست.</section>"))
            revoke_session(raw or "", organization_id=context.get("organization_id"))
            start_response("302 Found", _clear_cookies() + [("Location", "/manage/login")])
            return [b""]

        if not user_id:
            start_response("302 Found", [("Location", "/manage/login")])
            return [b""]

        if requires_password_change(user_id) and path not in {"/manage/password/change", "/manage/logout"}:
            start_response("302 Found", [("Location", "/manage/password/change")])
            return [b""]

        if path == "/manage/password/change":
            environ["sana.user_id"] = user_id
            environ["sana.csrf_token"] = csrf_cookie or ""
            environ["sana.raw_session"] = raw or ""
            from .password_wsgi import create_password_change_wsgi_app
            return create_password_change_wsgi_app()(environ, start_response)

        if path == "/manage/select":
            if method == "GET":
                return _reply(start_response, 200, _select_page(user_id, csrf_cookie or ""))
            if method != "POST":
                return _reply(start_response, 400, _page("درخواست نامعتبر", "روش درخواست پشتیبانی نمی‌شود."))
            form = _form(environ)
            token = form.get("csrf_token", "")
            if not csrf_cookie or not secrets.compare_digest(csrf_cookie, token) or not verify_csrf(raw or "", token):
                return _reply(start_response, 403, _page("دسترسی رد شد", "اعتبار فرم تأیید نشد."))
            org_id, branch_id = form.get("organization_id", ""), form.get("branch_id") or None
            if not set_session_context(raw or "", user_id, org_id, branch_id):
                return _reply(start_response, 403, _select_page(user_id, csrf_cookie, "این کسب‌وکار یا شعبه در محدوده مجوز شما نیست."))
            start_response("302 Found", [("Location", "/manage")])
            return [b""]

        if path == "/manage/branches":
            from json import dumps
            from .security import has_permission
            from urllib.parse import parse_qs
            org_id = (parse_qs(environ.get("QUERY_STRING", "")).get("organization_id") or [""])[0]
            if not any(x["id"] == org_id for x in _organizations(user_id)):
                return _reply(start_response, 403, _page("دسترسی رد شد", "دسترسی به این کسب‌وکار ندارید."))
            branches, all_access = _branches(user_id, org_id)
            payload = dumps({"all": all_access, "branches": [{"id": x[0], "name": x[1], "code": x[2]} for x in branches]}, ensure_ascii=False)
            start_response("200 OK", [("Content-Type", "application/json; charset=utf-8"), ("Cache-Control", "no-store")])
            return [payload.encode("utf-8")]

        if path == "/manage":
            if not context.get("organization_id"):
                start_response("302 Found", [("Location", "/manage/select")])
                return [b""]
            with session_scope() as db:
                org = db.get(Organization, context["organization_id"])
                branch = db.get(Branch, context.get("branch_id")) if context.get("branch_id") else None
            if not org or not org.is_active:
                return _reply(start_response, 403, _page("دسترسی رد شد", "کسب‌وکار فعال در دسترس نیست."))
            return _reply(start_response, 200, _dashboard(user_id, org.id, context.get("branch_id"), org.display_name, branch.name if branch else "", csrf_cookie or ""))

        if path == "/manage/access":
            if not context.get("organization_id"):
                start_response("302 Found", [("Location", "/manage/select")])
                return [b""]
            environ["sana.user_id"] = user_id
            environ["sana.organization_id"] = context["organization_id"]
            environ["sana.branch_id"] = context.get("branch_id")
            environ["sana.csrf_token"] = csrf_cookie or ""
            environ["sana.raw_session"] = raw or ""
            from .access_admin_wsgi import create_access_wsgi_app
            return create_access_wsgi_app()(environ, start_response)

        if path == "/manage/users":
            if not context.get("organization_id"):
                start_response("302 Found", [("Location", "/manage/select")])
                return [b""]
            environ["sana.user_id"] = user_id
            environ["sana.organization_id"] = context["organization_id"]
            environ["sana.branch_id"] = context.get("branch_id")
            environ["sana.csrf_token"] = csrf_cookie or ""
            environ["sana.raw_session"] = raw or ""
            from .users_wsgi import create_users_wsgi_app
            return create_users_wsgi_app()(environ, start_response)

        if path.startswith("/manage/reports") or path == "/manage/events":
            if not context.get("organization_id"):
                start_response("302 Found", [("Location", "/manage/select")])
                return [b""]
            environ["sana.user_id"] = user_id
            environ["sana.organization_id"] = context["organization_id"]
            environ["sana.branch_id"] = context.get("branch_id")
            return _reports_app(environ, start_response)

        return _reply(start_response, 404, _page("یافت نشد", "صفحه موردنظر پیدا نشد."))

    return application
