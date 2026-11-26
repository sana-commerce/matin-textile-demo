"""Authenticated password-change and one-time recovery WSGI endpoints."""
from __future__ import annotations


def create_password_change_wsgi_app():
    from .management_wsgi import _e, _form, _page, _reply
    from .security import verify_csrf
    from .user_security import PasswordRecoveryError, change_own_password

    def application(environ, start_response):
        user_id = environ.get("sana.user_id")
        raw_session = environ.get("sana.raw_session", "")
        csrf_cookie = environ.get("sana.csrf_token", "")
        if not user_id:
            return _reply(start_response, 401, _page("ورود لازم است", "ابتدا وارد شوید."))
        error = ""
        if environ.get("REQUEST_METHOD", "GET").upper() == "POST":
            form = _form(environ)
            token = form.get("csrf_token", "")
            if not csrf_cookie or token != csrf_cookie or not verify_csrf(raw_session, token):
                return _reply(start_response, 403, _page("درخواست نامعتبر", "اعتبار فرم تأیید نشد."))
            try:
                change_own_password(
                    user_id=user_id, current_password=form.get("current_password", ""),
                    new_password=form.get("new_password", ""),
                    current_session_token=raw_session,
                )
                start_response("302 Found", [("Location", "/manage/select")])
                return [b""]
            except PasswordRecoveryError as exc:
                error = str(exc)
        elif environ.get("REQUEST_METHOD", "GET").upper() != "GET":
            return _reply(start_response, 400, _page("درخواست نامعتبر", "روش درخواست پشتیبانی نمی‌شود."))
        notice = f'<p class="error">{_e(error)}</p>' if error else ""
        body = f'''<section class="card" style="max-width:520px;margin:8vh auto">
<h1>تغییر گذرواژه</h1><p>برای امنیت حساب، گذرواژه فعلی و یک گذرواژه جدید حداقل ۱۲ نویسه‌ای وارد کنید.</p>{notice}
<form method="post" action="/manage/password/change">
<input type="hidden" name="csrf_token" value="{_e(csrf_cookie)}">
<label>گذرواژه فعلی</label><input type="password" name="current_password" autocomplete="current-password" required>
<label>گذرواژه جدید</label><input type="password" name="new_password" minlength="12" autocomplete="new-password" required>
<button type="submit">تغییر گذرواژه</button></form></section>'''
        return _reply(start_response, 200, _page("تغییر گذرواژه", body))
    return application


def create_password_reset_wsgi_app():
    from .management_wsgi import _e, _form, _page, _reply
    from .user_security import PasswordRecoveryError, consume_password_reset
    from .security import clear_login_failures, login_is_throttled, record_failed_login

    def application(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        ip_address = environ.get("REMOTE_ADDR", "")
        if method == "POST":
            if login_is_throttled("password-reset-code", ip_address):
                return _reply(start_response, 429, _page("تلاش بیش از حد", "<section class='card'>تعداد تلاش‌ها بیش از حد مجاز است؛ ۱۵ دقیقه دیگر دوباره تلاش کنید.</section>"), [("Retry-After", "900")])
            form = _form(environ)
            token = form.get("code", "")
            try:
                consume_password_reset(
                    token=token,
                    new_password=form.get("new_password", ""),
                )
                clear_login_failures("password-reset-code", ip_address)
                body = '<section class="card"><h1>گذرواژه تغییر کرد</h1><p>اکنون می‌توانید با گذرواژه جدید وارد شوید.</p><a href="/manage/login">ورود به SANA</a></section>'
                return _reply(start_response, 200, _page("بازیابی گذرواژه", body))
            except PasswordRecoveryError as exc:
                record_failed_login("password-reset-code", ip_address, environ.get("HTTP_USER_AGENT"))
                error = str(exc)
        elif method == "GET":
            from urllib.parse import parse_qs
            token = (parse_qs(environ.get("QUERY_STRING", "")).get("code") or [""])[0]
            error = ""
        else:
            return _reply(start_response, 400, _page("درخواست نامعتبر", "روش درخواست پشتیبانی نمی‌شود."))
        notice = f'<p class="error">{_e(error)}</p>' if error else ""
        body = f'''<section class="card" style="max-width:520px;margin:8vh auto">
<h1>بازیابی گذرواژه</h1><p>کد یک‌بارمصرف پیامک‌شده را وارد کنید. کد پس از ۳۰ دقیقه منقضی می‌شود.</p>{notice}
<form method="post" action="/manage/password/reset">
<label>کد بازیابی پیامکی</label><input name="code" inputmode="numeric" pattern="[0-9]{8}" minlength="8" maxlength="8" required value="{_e(token)}">
<label>گذرواژه جدید</label><input type="password" name="new_password" minlength="12" autocomplete="new-password" required>
<button type="submit">ثبت گذرواژه جدید</button></form></section>'''
        return _reply(start_response, 200, _page("بازیابی گذرواژه", body))
    return application
