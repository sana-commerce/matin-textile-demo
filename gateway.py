# -*- coding: utf-8 -*-
"""Single-origin gateway for the Matin Textile local integration prototype.

This is an integration/demo scaffold. It is NOT production-ready: app sessions are
in-memory, and SQLite persistence/backup must be addressed before real customer use.
"""
from __future__ import annotations
import os, re, time, secrets, html, http.client, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import urlparse, parse_qs

# Internal services are loopback-only; the public listener is this gateway.
os.environ.setdefault('MATIN_PORT', '5101')
os.environ.setdefault('MATIN_PORTAL_PORT', '5102')
import app
import portal
import landing
from sana_storage import database_health

PUBLIC_PORT = int(os.environ.get('PORT', os.environ.get('MATIN_GATEWAY_PORT', '8000')))
GATE_SESSIONS: dict[str, dict] = {}
FAILURES: dict[str, list[float]] = {}
LOCK = threading.RLock()


def secure_request(handler):
    return handler.headers.get('X-Forwarded-Proto', '').lower() == 'https'


def cookie_header(name, value, path, secure):
    bits = [f'{name}={value}', f'Path={path}', 'HttpOnly', 'SameSite=Lax']
    if secure: bits.append('Secure')
    return '; '.join(bits)


class InternalServer(threading.Thread):
    def __init__(self, server):
        super().__init__(daemon=True)
        self.server = server
    def run(self):
        self.server.serve_forever(poll_interval=0.25)


class Gateway(BaseHTTPRequestHandler):
    server_version = 'MatinGateway/0.1'

    def log_message(self, fmt, *args):
        print('[gateway] ' + (fmt % args))

    def send_bytes(self, body: bytes, status=200, content_type='text/html; charset=utf-8', headers=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('Cache-Control', 'no-store')
        for k, v in (headers or []): self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD': self.wfile.write(body)

    def gate_session(self):
        jar = SimpleCookie(self.headers.get('Cookie', ''))
        morsel = jar.get('mt_gate')
        sid = morsel.value if morsel else ''
        now = time.time()
        with LOCK:
            s = GATE_SESSIONS.get(sid)
            if not s or now - s['created'] > 3600:
                sid = secrets.token_urlsafe(32)
                s = {'csrf': secrets.token_urlsafe(24), 'created': now}
                GATE_SESSIONS[sid] = s
                self._gate_cookie = cookie_header('mt_gate', sid, '/', secure_request(self))
            return sid, s

    def read_form(self):
        n = int(self.headers.get('Content-Length', '0') or 0)
        if n > 64 * 1024: raise ValueError('درخواست بیش از اندازه بزرگ است.')
        raw = self.rfile.read(n).decode('utf-8', 'replace') if n else ''
        return {k: v[-1] for k, v in parse_qs(raw, keep_blank_values=True).items()}

    def landing(self, error=''):
        sid, session = self.gate_session()
        body = landing.render_landing(session['csrf'], error)
        headers = []
        if getattr(self, '_gate_cookie', None):
            headers.append(('Set-Cookie', self._gate_cookie))
        self.send_bytes(body.encode('utf-8'), 200, headers=headers)

    def manager_login(self):
        _, s = self.gate_session()
        try: d = self.read_form()
        except ValueError as e: self.landing(str(e)); return
        if not secrets.compare_digest(d.get('csrf',''), s['csrf']):
            self.landing('نشست فرم معتبر نیست؛ صفحه را تازه‌سازی کنید.'); return
        ip = self.client_address[0]
        now = time.time()
        with LOCK:
            attempts = [t for t in FAILURES.get(ip, []) if now - t < 600]
            if len(attempts) >= 8:
                FAILURES[ip] = attempts
                self.landing('تعداد تلاش‌های ورود زیاد است. ده دقیقه دیگر دوباره تلاش کنید.'); return
        user = app.query_one('SELECT * FROM users WHERE username=?', (d.get('username','').strip(),))
        if not user or user['role'] != 'admin' or not app.verify_password(d.get('password',''), user['password_hash']):
            with LOCK: FAILURES[ip] = attempts + [now]
            self.landing('نام کاربری یا گذرواژه مدیر صحیح نیست.'); return
        with LOCK: FAILURES.pop(ip, None)
        app_sid = secrets.token_urlsafe(32)
        app.SESSIONS[app_sid] = {'csrf': secrets.token_urlsafe(24), 'lang':'fa', 'flash':[], 'user_id':user['id']}
        portal_sid = secrets.token_urlsafe(32)
        portal.SESS[portal_sid] = {'csrf': secrets.token_urlsafe(24), 'admin':True, 'admin_id':user['id']}
        headers = [
            ('Set-Cookie', cookie_header('matin_session', app_sid, '/manage', secure_request(self))),
            ('Set-Cookie', cookie_header('mt_portal', portal_sid, '/shop', secure_request(self))),
            ('Location', '/manage/'),
        ]
        self.send_bytes(b'', 303, headers=headers)

    def proxy(self, prefix, host_port):
        parsed = urlparse(self.path)
        suffix = parsed.path[len(prefix):] or '/'
        if not suffix.startswith('/'): suffix = '/' + suffix
        upstream_path = suffix + (('?' + parsed.query) if parsed.query else '')
        n = int(self.headers.get('Content-Length','0') or 0)
        if n > 2 * 1024 * 1024:
            self.send_bytes(b'Request too large', 413, 'text/plain; charset=utf-8'); return
        body = self.rfile.read(n) if n else None
        headers = {}
        for k, v in self.headers.items():
            if k.lower() not in {'host','connection','content-length','accept-encoding','cookie'}:
                headers[k] = v
        if self.headers.get('Cookie'): headers['Cookie'] = self.headers['Cookie']
        conn = http.client.HTTPConnection('127.0.0.1', host_port, timeout=25)
        try:
            conn.request(self.command, upstream_path, body=body, headers=headers)
            resp = conn.getresponse()
            payload = resp.read()
            out_headers=[]
            ctype = resp.getheader('Content-Type','text/html; charset=utf-8')
            for k, v in resp.getheaders():
                kl = k.lower()
                if kl in {'connection','transfer-encoding','content-length','server','date'}: continue
                if kl == 'location':
                    if prefix == '/manage' and v == '/login': v = '/'
                    elif v.startswith('/') and not v.startswith(prefix + '/') and v != prefix:
                        v = prefix + v
                if kl == 'set-cookie':
                    v = re.sub(r'(?i)Path=/(?:;|$)', lambda m: 'Path=' + prefix + (';' if m.group(0).endswith(';') else ''), v)
                    if secure_request(self) and 'secure' not in v.lower(): v += '; Secure'
                out_headers.append((k, v))
            # Clear the matching browser sessions when either account type signs out.
            if prefix == '/manage' and parsed.path == prefix + '/logout' and self.command == 'POST':
                jar = SimpleCookie(self.headers.get('Cookie', ''))
                if jar.get('matin_session'): app.SESSIONS.pop(jar['matin_session'].value, None)
                if jar.get('mt_portal'): portal.SESS.pop(jar['mt_portal'].value, None)
                out_headers.extend([
                    ('Set-Cookie', 'matin_session=; Path=/manage; Max-Age=0; HttpOnly; SameSite=Lax' + ('; Secure' if secure_request(self) else '')),
                    ('Set-Cookie', 'mt_portal=; Path=/shop; Max-Age=0; HttpOnly; SameSite=Lax' + ('; Secure' if secure_request(self) else '')),
                ])
            elif prefix == '/shop' and parsed.path == prefix + '/logout' and self.command == 'GET':
                jar = SimpleCookie(self.headers.get('Cookie', ''))
                if jar.get('mt_portal'): portal.SESS.pop(jar['mt_portal'].value, None)
                out_headers.append(('Set-Cookie', 'mt_portal=; Path=/shop; Max-Age=0; HttpOnly; SameSite=Lax' + ('; Secure' if secure_request(self) else '')))
            if 'text/html' in ctype or 'text/css' in ctype or 'javascript' in ctype:
                text = payload.decode('utf-8','replace')
                if prefix == '/manage':
                    text = text.replace('http://127.0.0.1:5001/admin','/shop/admin').replace('http://127.0.0.1:5001/','/shop/')
                # Prefix root-relative HTML/CSS URLs without double-prefixing gateway URLs.
                text = re.sub(r'((?:href|action|src)=[\"\'])/(?!manage/|shop/)([^\"\']*)', lambda m: m.group(1)+prefix+'/'+m.group(2), text, flags=re.I)
                text = text.replace("url('/static/", "url('"+prefix+"/static/")
                payload = text.encode('utf-8')
            self.send_response(resp.status)
            for k,v in out_headers: self.send_header(k,v)
            self.send_header('Content-Length',str(len(payload)))
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('Referrer-Policy','same-origin')
            if secure_request(self): self.send_header('Strict-Transport-Security','max-age=31536000; includeSubDomains')
            self.send_header('Cache-Control','no-store')
            self.end_headers()
            if self.command != 'HEAD': self.wfile.write(payload)
        except Exception as exc:
            print('PROXY ERROR:', repr(exc))
            self.send_bytes('سرویس موقتاً در دسترس نیست.'.encode(), 502)
        finally:
            conn.close()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == '/': self.landing(); return
        if path == '/healthz':
            try:
                conn = app.connect()
                health = database_health(conn)
                conn.close()
                if not health["ok"]:
                    raise RuntimeError("database integrity check failed")
                self.send_bytes(b'ok', 200, 'text/plain; charset=utf-8')
            except Exception as exc:
                print('[healthz] database check failed:', repr(exc))
                self.send_bytes(b'database unavailable', 503, 'text/plain; charset=utf-8')
            return
        if path == '/knowledge': self.send_bytes(landing.render_knowledge().encode('utf-8'), 200); return
        if path == '/manage/login': self.send_response(303); self.send_header('Location','/'); self.end_headers(); return
        if path == '/manage' or path.startswith('/manage/'): self.proxy('/manage',5101); return
        if path == '/shop' or path.startswith('/shop/'): self.proxy('/shop',5102); return
        self.send_bytes('Not found'.encode(),404,'text/plain; charset=utf-8')

    def do_POST(self):
        path = urlparse(self.path).path
        if path == '/manager-login': self.manager_login(); return
        if path == '/manage/login': self.send_response(303); self.send_header('Location','/'); self.end_headers(); return
        if path.startswith('/manage/'): self.proxy('/manage',5101); return
        if path.startswith('/shop/'): self.proxy('/shop',5102); return
        self.send_bytes('Not found'.encode(),404,'text/plain; charset=utf-8')


def main():
    app.init_db()
    portal.init()
    app_server = ThreadingHTTPServer(('127.0.0.1',5101), app.AppHandler)
    portal_server = ThreadingHTTPServer(('127.0.0.1',5102), portal.H)
    InternalServer(app_server).start(); InternalServer(portal_server).start()
    public = ThreadingHTTPServer(('0.0.0.0',PUBLIC_PORT), Gateway)
    print(f'MATIN TEXTILE gateway listening on 0.0.0.0:{PUBLIC_PORT}')
    try: public.serve_forever()
    finally:
        public.shutdown(); public.server_close(); app_server.shutdown(); portal_server.shutdown()

if __name__ == '__main__': main()
