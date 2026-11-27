"""Role, delegation and access-audit administration for the SANA management shell."""
from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import select

from .db import session_scope
from .models import Branch, Membership, Permission, Role, User
from .identity_core_models import Identity, IdentityUserAccountLink
from .access_control_models import (
    AccessAuditLog, IdentityDelegation, MembershipRoleAssignment,
    OrganizationMembership,
)
from .access_control_admin import (
    AccessControlError, assign_role, approve_delegation,
    create_delegation, revoke_delegation, _direct_permission_codes,
)
from .identity_bootstrap import ensure_identity_for_user_in_session


def _dt(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise AccessControlError("زمان واردشده معتبر نیست.")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def create_access_wsgi_app():
    from .management_wsgi import _e, _form, _page, _reply
    from .security import has_permission, verify_csrf

    def application(environ, start_response):
        actor_user_id = environ.get("sana.user_id")
        organization_id = environ.get("sana.organization_id")
        branch_id = environ.get("sana.branch_id")
        csrf = environ.get("sana.csrf_token", "")
        raw_session = environ.get("sana.raw_session", "")
        if not actor_user_id or not organization_id:
            return _reply(start_response, 401, _page("ورود لازم است", "برای ادامه وارد سامانه شوید."))

        permissions = {
            "access.roles.assign": has_permission(actor_user_id, organization_id, "access.roles.assign", branch_id),
            "access.delegations.create": has_permission(actor_user_id, organization_id, "access.delegations.create", branch_id),
            "access.delegations.approve": has_permission(actor_user_id, organization_id, "access.delegations.approve", branch_id),
            "access.delegations.manage": has_permission(actor_user_id, organization_id, "access.delegations.manage", branch_id),
            # Audit history is organization-wide in the current schema; require
            # an organization-scoped grant rather than exposing it to branch roles.
            "access.audit.view": has_permission(actor_user_id, organization_id, "access.audit.view", None),
        }
        if not any(permissions.values()):
            return _reply(start_response, 403, _page("دسترسی رد شد", "مجوز مدیریت نقش‌ها یا تفویض اختیار را ندارید."))

        error = success = ""
        method = environ.get("REQUEST_METHOD", "GET").upper()
        if method == "POST":
            form = _form(environ)
            token = form.get("csrf_token", "")
            if not csrf or token != csrf or not verify_csrf(raw_session, token):
                return _reply(start_response, 403, _page("درخواست نامعتبر", "اعتبار فرم تأیید نشد."))
            try:
                operation = form.get("operation", "")
                with session_scope() as db:
                    actor_link = db.scalar(select(IdentityUserAccountLink).where(
                        IdentityUserAccountLink.user_id == actor_user_id
                    ))
                    if not actor_link or actor_link.link_status != "active":
                        raise AccessControlError("هویت مرکزی مدیر فعال نیست.")
                    actor_identity = db.get(Identity, actor_link.identity_id)
                    if not actor_identity or actor_identity.status != "active":
                        raise AccessControlError("هویت مرکزی مدیر فعال نیست.")

                    if operation in {"assign_role", "create_delegation"}:
                        target_user_id = form.get("target_user_id", "")
                        target_identity_id = ensure_identity_for_user_in_session(db, target_user_id)
                        target_membership = db.scalar(select(OrganizationMembership).where(
                            OrganizationMembership.identity_id == target_identity_id,
                            OrganizationMembership.organization_id == organization_id,
                            OrganizationMembership.status == "active",
                        ))
                        if not target_membership:
                            raise AccessControlError("عضویت فعال کاربر در این کسب‌وکار پیدا نشد.")

                    if operation == "assign_role":
                        if not permissions["access.roles.assign"]:
                            raise AccessControlError("مجوز واگذاری نقش ندارید.")
                        scope_type = form.get("scope_type", "organization")
                        selected_branch = form.get("branch_id") or None
                        assign_role(
                            db, actor_identity_id=actor_identity.id,
                            membership_id=target_membership.id,
                            role_id=form.get("role_id", ""),
                            scope_type=scope_type, branch_id=selected_branch,
                        )
                        success = "نقش با کنترل محدوده و سطح اختیار واگذار شد."

                    elif operation == "create_delegation":
                        if not permissions["access.delegations.create"]:
                            raise AccessControlError("مجوز ایجاد تفویض اختیار ندارید.")
                        selected_scope = form.get("scope_type", "organization")
                        selected_branch = form.get("branch_id") or None
                        codes = form.get("permission_codes", "").split(",")
                        create_delegation(
                            db, delegator_identity_id=actor_identity.id,
                            delegate_membership_id=target_membership.id,
                            permission_codes=[x.strip() for x in codes if x.strip()],
                            scope_type=selected_scope, branch_id=selected_branch,
                            valid_from=_dt(form.get("valid_from", "")),
                            valid_until=_dt(form.get("valid_until", "")),
                            reason=form.get("reason", ""),
                        )
                        success = "درخواست تفویض ثبت شد و تا تأیید شخص ثالث فعال نخواهد شد."

                    elif operation == "approve_delegation":
                        if not permissions["access.delegations.approve"]:
                            raise AccessControlError("مجوز تأیید تفویض ندارید.")
                        approve_delegation(
                            db, delegation_id=form.get("delegation_id", ""),
                            approver_identity_id=actor_identity.id,
                        )
                        success = "تفویض اختیار پس از کنترل مستقل تأیید شد."

                    elif operation == "revoke_delegation":
                        revoke_delegation(
                            db, delegation_id=form.get("delegation_id", ""),
                            actor_identity_id=actor_identity.id,
                        )
                        success = "تفویض اختیار لغو شد."
                    else:
                        raise AccessControlError("عملیات درخواستی معتبر نیست.")
            except (AccessControlError, ValueError) as exc:
                error = str(exc)
        elif method != "GET":
            return _reply(start_response, 400, _page("درخواست نامعتبر", "روش درخواست پشتیبانی نمی‌شود."))

        actor_link = None
        with session_scope() as db:
            actor_link = db.scalar(select(IdentityUserAccountLink).where(
                IdentityUserAccountLink.user_id == actor_user_id
            ))
            actor_identity = db.get(Identity, actor_link.identity_id) if actor_link else None
            if not actor_identity or actor_link.link_status != "active" or actor_identity.status != "active":
                return _reply(start_response, 403, _page("هویت غیرفعال", "هویت مرکزی مدیر فعال نیست."))
            actor_codes = _direct_permission_codes(db, actor_identity.id, organization_id, branch_id)

            target_stmt = select(User.id, User.username, Membership.id).join(
                Membership, Membership.user_id == User.id
            ).where(
                Membership.organization_id == organization_id,
                Membership.is_active.is_(True), User.is_active.is_(True),
            )
            if branch_id:
                target_stmt = target_stmt.where(
                    (Membership.branch_id == branch_id) | Membership.branch_id.is_(None)
                )
            target_rows = db.execute(target_stmt.distinct().order_by(User.username)).all()
            branches = db.execute(select(Branch.id, Branch.name).where(
                Branch.organization_id == organization_id, Branch.is_active.is_(True)
            ).order_by(Branch.name)).all()
            roles = db.execute(select(Role.id, Role.title, Role.code, Role.is_system)
                               .order_by(Role.title)).all()
            role_options = "".join(
                f'<option value="{_e(rid)}">{_e(title)}{" (سیستمی)" if is_system else ""}</option>'
                for rid, title, code, is_system in roles
                if not is_system or "access.roles.assign_system" in actor_codes
            )
            target_options = "".join(
                f'<option value="{_e(uid)}">{_e(username)}</option>' for uid, username, _ in target_rows
            )
            branch_options = '<option value="">انتخاب شعبه</option>' + "".join(
                f'<option value="{_e(bid)}">{_e(name)}</option>' for bid, name in branches
            )

            assignments = db.execute(
                select(User.username, Role.title, MembershipRoleAssignment.scope_type,
                       MembershipRoleAssignment.status, Branch.name)
                .join(IdentityUserAccountLink, IdentityUserAccountLink.identity_id ==
                      OrganizationMembership.identity_id)
                .join(User, User.id == IdentityUserAccountLink.user_id)
                .join(OrganizationMembership, OrganizationMembership.identity_id ==
                      IdentityUserAccountLink.identity_id)
                .join(MembershipRoleAssignment, MembershipRoleAssignment.membership_id ==
                      OrganizationMembership.id)
                .join(Role, Role.id == MembershipRoleAssignment.role_id)
                .outerjoin(Branch, Branch.id == MembershipRoleAssignment.branch_id)
                .where(OrganizationMembership.organization_id == organization_id)
            )
            if branch_id:
                assignment_stmt = assignment_stmt.where(
                    (MembershipRoleAssignment.branch_id == branch_id)
                    | (MembershipRoleAssignment.scope_type == "organization")
                )
            assignments = db.execute(assignment_stmt.order_by(User.username, Role.title)).all()
            assignment_html = "".join(
                f'<tr><td>{_e(x[0])}</td><td>{_e(x[1])}</td><td>{ "سازمانی" if x[2] == "organization" else "شعبه: " + (x[4] or "") }</td><td>{_e(x[3])}</td></tr>'
                for x in assignments
            ) or '<tr><td colspan="4">نقش مرکزی برای نمایش وجود ندارد.</td></tr>'

            delegation_stmt = select(
                IdentityDelegation.id, IdentityDelegation.status,
                IdentityDelegation.scope_type, IdentityDelegation.valid_until,
                IdentityDelegation.delegator_identity_id,
                IdentityDelegation.delegate_identity_id, IdentityDelegation.reason,
                IdentityDelegation.branch_id,
            ).where(IdentityDelegation.organization_id == organization_id)
            if branch_id:
                delegation_stmt = delegation_stmt.where(
                    (IdentityDelegation.branch_id == branch_id)
                    | (IdentityDelegation.scope_type == "organization")
                )
            if not any(permissions[x] for x in (
                "access.delegations.create", "access.delegations.approve",
                "access.delegations.manage",
            )):
                delegation_stmt = delegation_stmt.where(
                    IdentityDelegation.delegator_identity_id == actor_identity.id
                )
            delegations = db.execute(
                delegation_stmt.order_by(IdentityDelegation.created_at.desc()).limit(100)
            ).all()
            delegation_rows = []
            for d in delegations:
                forms = []
                if d[1] == "pending" and permissions["access.delegations.approve"]:
                    forms.append(f'''<form method="post" class="inline-form"><input type="hidden" name="csrf_token" value="{_e(csrf)}"><input type="hidden" name="operation" value="approve_delegation"><input type="hidden" name="delegation_id" value="{_e(d[0])}"><button>تأیید مستقل</button></form>''')
                if d[1] in {"pending", "active"} and (
                    permissions["access.delegations.manage"] or d[4] == actor_identity.id
                ):
                    forms.append(f'''<form method="post" class="inline-form"><input type="hidden" name="csrf_token" value="{_e(csrf)}"><input type="hidden" name="operation" value="revoke_delegation"><input type="hidden" name="delegation_id" value="{_e(d[0])}"><button class="secondary">لغو</button></form>''')
                delegation_rows.append(
                    f'<tr><td>{_e(d[1])}</td><td>{ "سازمانی" if d[2] == "organization" else "شعبه" }</td><td>{_e(d[3])}</td><td>{_e(d[6] or "—")}</td><td>{"".join(forms) or "—"}</td></tr>'
                )
            delegation_html = "".join(delegation_rows) or '<tr><td colspan="5">تفویضی ثبت نشده است.</td></tr>'

            audit_rows = []
            if permissions["access.audit.view"]:
                audits = db.execute(select(
                    AccessAuditLog.permission_code, AccessAuditLog.decision,
                    AccessAuditLog.decision_reason, AccessAuditLog.occurred_at,
                ).where(AccessAuditLog.organization_id == organization_id)
                 .order_by(AccessAuditLog.occurred_at.desc()).limit(100)).all()
                audit_rows = [
                    f'<tr><td>{_e(x[0])}</td><td>{_e(x[1])}</td><td>{_e(x[2])}</td><td>{_e(x[3])}</td></tr>'
                    for x in audits
                ]

        target_select = f'<label>عضو مقصد</label><select name="target_user_id" required>{target_options}</select>'
        branch_select = f'<label>محدوده شعبه (فقط برای نقش/تفویض شعبه‌ای)</label><select name="branch_id">{branch_options}</select>'
        forms = []
        if permissions["access.roles.assign"]:
            forms.append(f'''<section class="card"><h2>واگذاری نقش</h2><form method="post">
<input type="hidden" name="csrf_token" value="{_e(csrf)}"><input type="hidden" name="operation" value="assign_role">
{target_select}<label>نقش</label><select name="role_id" required>{role_options}</select>
<label>محدوده</label><select name="scope_type"><option value="organization">کل سازمان</option><option value="branch">یک شعبه</option></select>
{branch_select}<button>ثبت واگذاری نقش</button></form><p class="small">نقش فقط در صورتی واگذار می‌شود که تمام مجوزهای آن را در همان محدوده داشته باشید.</p></section>''')
        delegable_codes = sorted(actor_codes - {"access.delegations.create", "access.delegations.approve", "access.delegations.manage"})
        if permissions["access.delegations.create"]:
            checkboxes = "".join(
                f'<label class="permission-option"><input type="checkbox" name="permission_codes" value="{_e(code)}"> {_e(code)}</label>'
                for code in delegable_codes
            )
            forms.append(f'''<section class="card"><h2>تفویض موقت اختیار</h2><form method="post">
<input type="hidden" name="csrf_token" value="{_e(csrf)}"><input type="hidden" name="operation" value="create_delegation">
{target_select}<label>محدوده</label><select name="scope_type"><option value="organization">کل سازمان</option><option value="branch">یک شعبه</option></select>{branch_select}
<div class="grid"><div><label>شروع اعتبار (UTC)</label><input type="datetime-local" name="valid_from" required></div><div><label>پایان اعتبار (UTC)</label><input type="datetime-local" name="valid_until" required></div></div>
<label>مجوزهای قابل تفویض</label><div class="permission-list">{checkboxes or "مجوز مستقیمی برای تفویض وجود ندارد."}</div>
<label>دلیل (اختیاری)</label><input name="reason" maxlength="1000"><button>ثبت برای تأیید شخص ثالث</button></form></section>''')
        audit_section = ""
        if permissions["access.audit.view"]:
            audit_section = f'<section class="card"><h2>گزارش ممیزی دسترسی</h2><div style="overflow-x:auto"><table><tr><th>مجوز</th><th>تصمیم</th><th>دلیل</th><th>زمان</th></tr>{"".join(audit_rows) or "<tr><td colspan=4>موردی ثبت نشده است.</td></tr>"}</table></div></section>'
        notice = (f'<p class="error">{_e(error)}</p>' if error else "") + (f'<p class="success">{_e(success)}</p>' if success else "")
        content = f'''<header class="top card"><div><h1>نقش‌ها و تفویض اختیار</h1><p class="muted">واگذاری نقش، تفویض موقت و ممیزی با کنترل مجوزهای مرکزی SANA</p></div><a href="/manage">بازگشت به داشبورد</a></header>
{notice}
{"".join(forms)}
<section class="card"><h2>نقش‌های ثبت‌شده</h2><div style="overflow-x:auto"><table><tr><th>کاربر</th><th>نقش</th><th>محدوده</th><th>وضعیت</th></tr>{assignment_html}</table></div></section>
<section class="card"><h2>درخواست‌ها و تفویض‌های ثبت‌شده</h2><div style="overflow-x:auto"><table><tr><th>وضعیت</th><th>محدوده</th><th>پایان اعتبار</th><th>دلیل</th><th>عملیات</th></tr>{delegation_html}</table></div></section>
{audit_section}'''
        page = _page("مدیریت دسترسی", content)
        page = page.replace("</style>", """
.success{background:#e8f5ef;color:#17623d;padding:10px;border-radius:9px}
table{width:100%;border-collapse:collapse}th,td{text-align:right;padding:10px;border-bottom:1px solid #e3e9ed;white-space:nowrap}
.inline-form{display:inline-block;margin:2px}.secondary{background:#687887}
.permission-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:8px;padding:10px;background:#f7f9fa;border-radius:9px}
.permission-option{display:flex;align-items:center;gap:8px;font-weight:normal}.permission-option input{width:auto}
</style>""")
        return _reply(start_response, 200, page)

    return application
