"""Persian RTL user administration page mounted inside the trusted SANA shell."""
from __future__ import annotations
from sqlalchemy import select


def create_users_wsgi_app():
    from .management_wsgi import _e, _form, _page, _reply
    from .db import session_scope
    from .models import Branch
    from .security import verify_csrf
    from .user_admin import UserAdminError, assignable_roles, create_or_assign_user, list_users, update_membership
    from .user_security import PasswordRecoveryError, send_password_reset_code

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

        error, success = "", ""
        method = environ.get("REQUEST_METHOD", "GET").upper()
        if method == "POST":
            form = _form(environ)
            token = form.get("csrf_token", "")
            if not csrf_cookie or token != csrf_cookie or not verify_csrf(raw_session, token):
                return _reply(start_response, 403, _page("درخواست نامعتبر", "اعتبار فرم تأیید نشد."))
            try:
                if not can_manage:
                    raise UserAdminError("اجازه تغییر کاربران را ندارید.")
                operation = form.get("operation", "create")
                if operation == "create":
                    create_or_assign_user(
                        actor_id=user_id, organization_id=organization_id,
                        branch_id=branch_id, username=form.get("username", ""),
                        display_name=form.get("display_name", ""),
                        password=form.get("password", ""), role_id=form.get("role_id", ""),
                        target_branch_id=(branch_id if branch_id else (form.get("target_branch_id") or None)),
                    )
                    success = "کاربر یا عضویت او با موفقیت ثبت شد."
                elif operation == "password_reset":
                    masked = send_password_reset_code(
                        actor_id=user_id, organization_id=organization_id,
                        branch_id=branch_id, target_user_id=form.get("target_user_id", ""),
                    )
                    success = f"کد بازیابی به شماره ثبت‌شده {masked} ارسال شد و ۳۰ دقیقه اعتبار دارد."
                elif operation in {"update", "deactivate", "reactivate"}:
                    update_membership(
                        actor_id=user_id, organization_id=organization_id,
                        branch_id=branch_id, membership_id=form.get("membership_id", ""),
                        role_id=form.get("role_id") if operation == "update" else None,
                        target_branch_id=(branch_id if branch_id else (form.get("target_branch_id") or None)) if operation == "update" else None,
                        display_name=form.get("display_name") if operation == "update" else ...,
                        phone=form.get("phone") if operation == "update" else ...,
                        email=form.get("email") if operation == "update" else ...,
                        is_active=(False if operation == "deactivate" else True if operation == "reactivate" else None),
                    )
                    success = "تغییر عضویت با موفقیت ثبت شد."
                else:
                    raise UserAdminError("عملیات درخواستی معتبر نیست.")
            except (UserAdminError, PasswordRecoveryError) as exc:
                error = str(exc)
        elif method != "GET":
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

        edit_branch_options = ""
        if can_manage and branch_id is None:
            with session_scope() as db:
                edit_branches = db.execute(select(Branch.id, Branch.name).where(
                    Branch.organization_id == organization_id, Branch.is_active.is_(True)
                ).order_by(Branch.name)).all()
            edit_branch_options = '<option value="">همه شعب سازمان</option>' + "".join(
                f'<option value="{_e(bid)}">{_e(name)}</option>' for bid, name in edit_branches
            )
        row_html = ""
        for row in rows:
            active_label = "فعال" if row["membership_active"] else "غیرفعال"
            row_branch_options = '<option value="" ' + ('selected' if row["scope_branch_id"] is None else '') + '>همه شعب سازمان</option>' + "".join(
                f'<option value="{_e(bid)}" {"selected" if bid == row["scope_branch_id"] else ""}>{_e(name)}</option>'
                for bid, name in (edit_branches if can_manage and branch_id is None else [])
            )
            account_label = "فعال" if row["active"] else "حساب غیرفعال"
            actions = ""
            if can_manage:
                edit_options = "".join(
                    f'<option value="{_e(role["id"])}" {"selected" if role["title"] == row["role"] else ""}>{_e(role["title"])}</option>'
                    for role in roles
                )
                edit_form = f'''<details class="edit-details"><summary>ویرایش مشخصات و دسترسی</summary>
<form method="post" action="/manage/users" class="edit-form">
<input type="hidden" name="csrf_token" value="{_e(csrf_cookie)}"><input type="hidden" name="operation" value="update">
<input type="hidden" name="membership_id" value="{_e(row["membership_id"])}">
<label>نام نمایشی در این کسب‌وکار</label><input name="display_name" maxlength="240" value="{_e(row["display_name"])}">
<label>شماره تماس این کسب‌وکار</label><input name="phone" maxlength="40" value="{_e(row["phone"] or "")}">
<label>ایمیل این کسب‌وکار</label><input name="email" type="email" maxlength="254" value="{_e(row["email"] or "")}">
<label>نقش</label><select name="role_id" aria-label="نقش جدید">{edit_options}</select>
{f'<label>محدوده شعبه</label><select name="target_branch_id">{row_branch_options}</select>' if branch_id is None else '<p class="small">محدوده شعبه قابل تغییر توسط مدیر شعبه نیست.</p>'}
<button type="submit">ذخیره تغییرات</button></form></details>''' if edit_options else ""
                if row.get("role_code") == "organization_owner":
                    edit_form = '<p class="small">عضویت مالک سازمان فقط توسط مالک دیگر قابل مدیریت است.</p>'
                state_op = "deactivate" if row["membership_active"] else "reactivate"
                state_label = "غیرفعال‌سازی عضویت" if row["membership_active"] else "فعال‌سازی مجدد"
                state_form = f'''<form method="post" action="/manage/users" class="inline-form">
<input type="hidden" name="csrf_token" value="{_e(csrf_cookie)}"><input type="hidden" name="operation" value="{state_op}">
<input type="hidden" name="membership_id" value="{_e(row["membership_id"])}"><button type="submit" class="secondary">{state_label}</button></form>'''
                reset_form = f'''<form method="post" action="/manage/users" class="inline-form">
<input type="hidden" name="csrf_token" value="{_e(csrf_cookie)}"><input type="hidden" name="operation" value="password_reset">
<input type="hidden" name="target_user_id" value="{_e(row["user_id"])}"><button type="submit" class="secondary">ارسال کد بازیابی</button></form>'''
                actions = edit_form + state_form + reset_form
            row_html += f'<tr><td>{_e(row["username"])}</td><td>{_e(row["display_name"])}</td><td>{_e(row["phone"] or "—")}<br>{_e(row["email"] or "")}</td><td>{_e(row["role"])}</td><td>{_e(row["branch"])}</td><td>{active_label} / {account_label}</td><td>{actions}</td></tr>'
        row_html = row_html or '<tr><td colspan="7">کاربری برای نمایش وجود ندارد یا مجوز مشاهده فهرست صادر نشده است.</td></tr>'

        form_html = ""
        if can_manage and roles:
            form_html = f"""
<section class="card"><h2>افزودن کاربر یا واگذاری نقش</h2>
<p class="small">اگر نام کاربری از قبل در SANA وجود داشته باشد، فقط عضویت سازمانی اضافه می‌شود و گذرواژه تغییر نمی‌کند. حساب جدید پس از ورود اول باید گذرواژه اولیه خود را تغییر دهد.</p>
<form method="post" action="/manage/users">
<input type="hidden" name="csrf_token" value="{_e(csrf_cookie)}"><input type="hidden" name="operation" value="create">
<div class="grid"><div><label>نام کاربری</label><input name="username" minlength="3" maxlength="100" required autocomplete="off"></div>
<div><label>نام و نام خانوادگی / عنوان نمایشی</label><input name="display_name" minlength="2" maxlength="180" required></div>
<div><label>گذرواژه اولیه (فقط برای حساب جدید)</label><input type="password" name="password" minlength="12" autocomplete="new-password"></div>
<div><label>نقش قابل واگذاری</label><select name="role_id" required>{role_options}</select></div></div>
{branch_options}<button type="submit">ثبت کاربر و عضویت</button></form></section>"""
        elif can_manage:
            form_html = '<section class="card"><h2>مدیریت کاربران</h2><p class="muted">نقشی با سطح دسترسی قابل واگذاری برای حساب شما تعریف نشده است.</p></section>'

        notice = (f'<p class="error">{_e(error)}</p>' if error else "") + (f'<p class="success">{_e(success)}</p>' if success else "")
        content = f"""
<header class="top card"><div><h1>مدیریت کاربران و دسترسی‌ها</h1><p class="muted">ویرایش نقش و فعال‌سازی عضویت در محدوده همین کسب‌وکار؛ سوابق حذف نمی‌شوند.</p></div><a href="/manage">بازگشت به داشبورد</a></header>
{notice}{form_html}
<section class="card"><h2>فهرست کاربران و عضویت‌ها</h2><div style="overflow-x:auto"><table><thead><tr><th>نام کاربری</th><th>نام نمایشی</th><th>تماس</th><th>نقش</th><th>محدوده</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody>{row_html}</tbody></table></div></section>"""
        page = _page("مدیریت کاربران", content)
        page = page.replace("</style>", ".success{background:#e8f5ef;color:#17623d;padding:10px;border-radius:9px}table{width:100%;border-collapse:collapse}th,td{text-align:right;padding:10px;border-bottom:1px solid #e3e9ed;white-space:nowrap}.inline-form{display:inline-flex;gap:6px;align-items:center;margin:3px}.inline-form select{min-width:110px}.secondary{background:#687887}.edit-details{min-width:230px}.edit-details summary{cursor:pointer;color:#176e69;font-weight:bold}.edit-form{padding:10px;border:1px solid #e3e9ed;border-radius:10px;min-width:240px}.edit-form button{margin-top:8px}</style>")
        return _reply(start_response, 200, page)

    return application
