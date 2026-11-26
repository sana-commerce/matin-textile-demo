"""Persian RTL user administration page mounted inside the trusted SANA shell."""
from __future__ import annotations

from sqlalchemy import select


def create_users_wsgi_app():
    # Imported lazily to avoid a module cycle with the parent management shell.
    from .management_wsgi import _e, _form, _page, _reply
    from .db import session_scope
    from .models import Branch
    from .security import verify_csrf
    from .user_admin import (
        UserAdminError, assignable_roles, create_or_assign_user, list_users,
    )

    def application(environ, start_response):
        user_id = environ.get("sana.user_id")
        organization_id = environ.get("sana.organization_id")
        branch_id = environ.get("sana.branch_id")
        csrf_cookie = environ.get("sana.csrf_token", "")
        raw_session = environ.get("sana.raw_session", "")
        if not user_id or not organization_id:
            return _reply(start_response, 401, _page("ورود لازم است", "برای ادامه وارد سامانه شوید."))
        from .security import has_permission
        can_view = has_permission(user_id, organization_id, "users.view", branch_id)
        can_manage = has_permission(user_id, organization_id, "users.manage", branch_id)
        if not can_view and not can_manage:
            return _reply(start_response, 403, _page("دسترسی رد شد", "مجوز مشاهده یا مدیریت کاربران را ندارید."))

        error = ""
        success = ""
        if environ.get("REQUEST_METHOD", "GET").upper() == "POST":
            form = _form(environ)
            token = form.get("csrf_token", "")
            if not csrf_cookie or token != csrf_cookie or not verify_csrf(raw_session, token):
                return _reply(start_response, 403, _page("درخواست نامعتبر", "اعتبار فرم تأیید نشد."))
            try:
                create_or_assign_user(
                    actor_id=user_id, organization_id=organization_id,
                    branch_id=branch_id, username=form.get("username", ""),
                    display_name=form.get("display_name", ""),
                    password=form.get("password", ""), role_id=form.get("role_id", ""),
                    target_branch_id=(branch_id if branch_id else (form.get("target_branch_id") or None)),
                )
                success = "کاربر یا عضویت او با موفقیت ثبت شد."
            except UserAdminError as exc:
                error = str(exc)
        elif environ.get("REQUEST_METHOD", "GET").upper() != "GET":
            return _reply(start_response, 400, _page("درخواست نامعتبر", "روش درخواست پشتیبانی نمی‌شود."))

        rows = []
        if can_view:
            try:
                rows = list_users(actor_id=user_id, organization_id=organization_id, branch_id=branch_id)
            except UserAdminError as exc:
                error = error or str(exc)
        roles = assignable_roles(actor_id=user_id, organization_id=organization_id, branch_id=branch_id) if can_manage else []
        role_options = "".join(
            f'<option value="{_e(role["id"])}">{_e(role["title"])}</option>' for role in roles
        )
        branch_options = ""
        if can_manage and branch_id is None:
            with session_scope() as db:
                branches = db.execute(select(Branch.id, Branch.name).where(
                    Branch.organization_id == organization_id, Branch.is_active.is_(True)
                ).order_by(Branch.name)).all()
            branch_options = '<label>محدوده عضویت</label><select name="target_branch_id"><option value="">همه شعب سازمان</option>' + "".join(
                f'<option value="{_e(bid)}">{_e(name)}</option>' for bid, name in branches
            ) + '</select>'
        elif branch_id:
            branch_options = '<p class="small">عضویت فقط در شعبه فعال شما ثبت می‌شود.</p>'

        row_html = "".join(
            f'<tr><td>{_e(row["username"])}</td><td>{_e(row["role"])}</td><td>{_e(row["branch"])}</td><td>{"فعال" if row["active"] else "غیرفعال"}</td></tr>'
            for row in rows
        ) or '<tr><td colspan="4">کاربری برای نمایش وجود ندارد یا مجوز مشاهده فهرست صادر نشده است.</td></tr>'
        form_html = ""
        if can_manage:
            form_html = f"""
<section class="card"><h2>افزودن کاربر یا واگذاری نقش</h2>
<p class="small">اگر نام کاربری از قبل در SANA وجود داشته باشد، فقط عضویت سازمانی اضافه می‌شود و گذرواژه تغییر نمی‌کند. برای حساب جدید، گذرواژه اولیه حداقل ۱۲ نویسه‌ای تعیین کنید و آن را از مسیر امن به صاحب حساب برسانید.</p>
<form method="post" action="/manage/users">
<input type="hidden" name="csrf_token" value="{_e(csrf_cookie)}">
<div class="grid"><div><label>نام کاربری</label><input name="username" minlength="3" maxlength="100" required autocomplete="off"></div>
<div><label>نام و نام خانوادگی / عنوان نمایشی</label><input name="display_name" minlength="2" maxlength="180" required></div>
<div><label>گذرواژه اولیه (فقط برای حساب جدید)</label><input type="password" name="password" minlength="12" autocomplete="new-password"></div>
<div><label>نقش قابل واگذاری</label><select name="role_id" required>{role_options}</select></div></div>
{branch_options}
<button type="submit">ثبت کاربر و عضویت</button></form></section>"""
            if not roles:
                form_html = '<section class="card"><h2>مدیریت کاربران</h2><p class="muted">نقشی با سطح دسترسی قابل واگذاری برای حساب شما تعریف نشده است.</p></section>'
        notice = (f'<p class="error">{_e(error)}</p>' if error else "") + (f'<p class="success">{_e(success)}</p>' if success else "")
        content = f"""
<header class="top card"><div><h1>مدیریت کاربران و دسترسی‌ها</h1><p class="muted">عضویت‌ها و نقش‌ها در محدوده همین کسب‌وکار مدیریت می‌شوند.</p></div><a href="/manage">بازگشت به داشبورد</a></header>
{notice}
{form_html}
<section class="card"><h2>فهرست کاربران و عضویت‌ها</h2><div style="overflow-x:auto"><table><thead><tr><th>نام کاربری</th><th>نقش</th><th>محدوده</th><th>وضعیت حساب</th></tr></thead><tbody>{row_html}</tbody></table></div></section>"""
        page = _page("مدیریت کاربران", content)
        page = page.replace("</style>", ".success{background:#e8f5ef;color:#17623d;padding:10px;border-radius:9px}table{width:100%;border-collapse:collapse}th,td{text-align:right;padding:10px;border-bottom:1px solid #e3e9ed;white-space:nowrap}</style>")
        return _reply(start_response, 200, page)

    return application
