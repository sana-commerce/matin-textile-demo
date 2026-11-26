# -*- coding: utf-8 -*-
"""MATIN TEXTILE customer portal. Uses the same SQLite database as app.py."""
import os, sqlite3, secrets, hashlib, hmac, html, json, mimetypes, time, urllib.request, urllib.error
from pathlib import Path
from datetime import datetime, date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import urlparse, parse_qs, quote

BASE = Path(__file__).resolve().parent
DB = Path(os.environ.get('MATIN_DB_PATH', str(BASE / 'data' / 'matin_textile.sqlite3')))
PORT = int(os.environ.get('MATIN_PORTAL_PORT', '5001'))
SESS = {}
AUTH_FAILURES = {}

def auth_blocked(ip, kind):
    now = time.time()
    key = (ip, kind)
    recent = [t for t in AUTH_FAILURES.get(key, []) if now - t < 600]
    AUTH_FAILURES[key] = recent
    return len(recent) >= 8

def auth_failed(ip, kind):
    AUTH_FAILURES.setdefault((ip, kind), []).append(time.time())

def auth_succeeded(ip, kind):
    AUTH_FAILURES.pop((ip, kind), None)


def db():
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('PRAGMA busy_timeout=20000')
    return c


def esc(x):
    return html.escape('' if x is None else str(x), quote=True)


def money(x):
    return format(int(round(float(x or 0))), ',')


def hashpw(p, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + '$' + hashlib.pbkdf2_hmac('sha256', p.encode(), bytes.fromhex(salt), 240000).hex()


def verify(p, v):
    try:
        salt, d = v.split('$', 1)
        return hmac.compare_digest(hashlib.pbkdf2_hmac('sha256', p.encode(), bytes.fromhex(salt), 240000).hex(), d)
    except Exception:
        return False


def init():
    c = db()
    c.executescript('''
    CREATE TABLE IF NOT EXISTS portal_accounts(
      id INTEGER PRIMARY KEY,
      customer_id INTEGER NOT NULL UNIQUE REFERENCES customers(id) ON DELETE CASCADE,
      username TEXT UNIQUE NOT NULL,
      password_hash TEXT NOT NULL,
      created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS portal_requests(
      id INTEGER PRIMARY KEY, request_no TEXT UNIQUE NOT NULL,
      customer_id INTEGER NOT NULL REFERENCES customers(id),
      product_id INTEGER NOT NULL REFERENCES products(id),
      quantity_m REAL NOT NULL, unit_price INTEGER NOT NULL, notes TEXT,
      status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL,
      reviewed_at TEXT, admin_note TEXT, order_id INTEGER REFERENCES orders(id)
    );
    CREATE INDEX IF NOT EXISTS idx_portal_requests_status ON portal_requests(status);
    CREATE TABLE IF NOT EXISTS portal_web_orders(
      id INTEGER PRIMARY KEY, request_no TEXT UNIQUE NOT NULL,
      customer_id INTEGER NOT NULL REFERENCES customers(id),
      notes TEXT, status TEXT NOT NULL DEFAULT 'pending',
      created_at TEXT NOT NULL, reviewed_at TEXT, admin_note TEXT,
      order_id INTEGER REFERENCES orders(id)
    );
    CREATE TABLE IF NOT EXISTS portal_web_order_items(
      id INTEGER PRIMARY KEY, web_order_id INTEGER NOT NULL REFERENCES portal_web_orders(id) ON DELETE CASCADE,
      product_id INTEGER NOT NULL REFERENCES products(id),
      dye_lot_id INTEGER REFERENCES dye_lots(id), color TEXT NOT NULL,
      quantity_m REAL NOT NULL, unit_price INTEGER NOT NULL, notes TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_portal_web_orders_customer ON portal_web_orders(customer_id, id);
    CREATE TABLE IF NOT EXISTS portal_registration_otps(
      phone TEXT PRIMARY KEY, code_hash TEXT NOT NULL, payload_json TEXT NOT NULL,
      expires_at REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
      last_sent_at REAL NOT NULL, created_at TEXT NOT NULL
    );
    ''')
    c.commit()
    c.close()


CSS = r'''<style>
:root{--navy:#14263d;--navy2:#203b58;--teal:#168c87;--gold:#c49a50;--ink:#1d2939;--muted:#687386;--bg:#f6f5f1;--line:#e6e9ed;--white:#fff;--soft:#edf4f2}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.9 Tahoma,Arial,sans-serif}a{color:inherit;text-decoration:none}button,input,select,textarea{font:inherit}
.topbar{background:#0d1c2d;color:#dce5ee;padding:6px 5%;font-size:11px;display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}
.head{position:sticky;top:0;z-index:30;background:rgba(20,38,61,.97);backdrop-filter:blur(12px);color:white;padding:12px 5%;display:flex;justify-content:space-between;gap:20px;align-items:center;flex-wrap:wrap;box-shadow:0 5px 22px #10213618}.brand{display:flex;align-items:center;gap:11px}.brand-mark{width:44px;height:44px;border:1px solid #d8b66f;border-radius:14px;display:grid;place-items:center;color:#e4c27d;font-weight:bold;font-size:20px;background:#ffffff08}.brand b{font-size:19px;letter-spacing:1px;display:block;line-height:1.25}.brand span{display:block;color:#e4c27d;font-size:14px}.nav{display:flex;gap:17px;align-items:center;flex-wrap:wrap}.nav a{color:#f4f7fa;font-size:12px;transition:color .2s}.nav a:hover{color:#e4c27d}.nav .nav-cta{background:var(--gold);color:#18283b;padding:7px 13px;border-radius:9px;font-weight:bold}
.main{max-width:1320px;margin:0 auto;padding:25px 20px 70px}.hero{border-radius:26px;overflow:hidden;background:linear-gradient(90deg,rgba(13,27,45,.08) 0%,rgba(13,27,45,.55) 43%,rgba(13,27,45,.96) 100%),url('/static/textile-hero.jpg') center/cover no-repeat;color:white;padding:58px 6%;position:relative;min-height:430px;display:flex;align-items:center;box-shadow:0 20px 55px #13263d22}.hero:before{content:'';position:absolute;inset:0;background:linear-gradient(120deg,transparent 25%,#ffffff0b 50%,transparent 75%);background-size:220% 100%;animation:heroShimmer 12s ease-in-out infinite;pointer-events:none}.hero:after{content:'MATIN';position:absolute;left:4%;bottom:-35px;font-size:clamp(65px,13vw,170px);line-height:1;color:#ffffff0b;font-weight:bold;letter-spacing:-8px;pointer-events:none}.hero-copy{max-width:690px;position:relative;z-index:1;margin-right:auto}.eyebrow{color:#e7c985;font-weight:bold;letter-spacing:1px;font-size:11px}.hero h1{font-size:clamp(27px,3vw,40px);line-height:1.55;margin:10px 0 12px}.hero p{font-size:14px;color:#e1e9ef;max-width:650px;margin:0 0 23px}.actions{display:flex;gap:10px;flex-wrap:wrap}.btn{display:inline-flex;align-items:center;justify-content:center;gap:7px;border:0;border-radius:11px;background:var(--teal);color:white;padding:10px 17px;text-decoration:none;cursor:pointer;font:inherit;font-weight:bold;transition:transform .18s,box-shadow .18s,background .18s}.btn:hover{transform:translateY(-2px);box-shadow:0 7px 18px #10213620}.btn.gold{background:var(--gold);color:#1b2c40}.btn.light{background:#eef3f5;color:#21374c}.btn.outline{background:transparent;border:1px solid #ffffff80;color:white}.btn.red{background:#fff0ee;color:#b42318}.btn.small{padding:6px 10px;font-size:12px}.hero-points{display:flex;gap:20px;flex-wrap:wrap;margin-top:26px;color:#e8eef2;font-size:12px}.hero-points span:before{content:'✓';color:#e4c27d;font-weight:bold;margin-left:6px}.hero-stamp{position:absolute;left:6%;bottom:32px;z-index:1;border:1px solid #ffffff55;border-radius:14px;padding:9px 15px;background:#0d1c2d70;color:#f5e4bd;font-size:12px;backdrop-filter:blur(8px)}
.section{margin:43px 0}.section-head{text-align:center;margin:0 auto 23px;max-width:760px}.section-head .eyebrow{color:#9b7736}.section-head h1,.section-head h2{font-size:25px;margin:4px 0 6px;color:var(--navy)}.section-head p{color:var(--muted);margin:0}.search-strip{max-width:880px;margin:-22px auto 0;position:relative;z-index:3;background:white;border:1px solid var(--line);border-radius:16px;padding:12px;box-shadow:0 12px 34px #13263d15;display:flex;gap:10px}.search-strip input{flex:1;min-width:0;border:0;outline:0;padding:7px 10px;background:transparent}.search-strip button{white-space:nowrap}
.feature-grid,.category-grid,.steps,.grid,.product-preview-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:15px}.feature,.step,.panel{background:white;border:1px solid var(--line);border-radius:17px;padding:20px;box-shadow:0 7px 24px #14263d0a}.feature{transition:transform .2s,box-shadow .2s}.feature:hover{transform:translateY(-3px);box-shadow:0 14px 30px #14263d12}.feature .symbol{width:44px;height:44px;border-radius:14px;background:#edf6f5;color:var(--teal);display:grid;place-items:center;font-size:20px}.feature h3,.category h3{margin:9px 0 4px;color:var(--navy);font-size:16px}.feature p,.category p,.step p{margin:0;color:var(--muted);font-size:12px}
.category-card{min-height:155px;position:relative;overflow:hidden;border-radius:17px;padding:18px;color:white;background:linear-gradient(135deg,#213a55,#356a70);box-shadow:0 8px 24px #14263d12;transition:transform .2s}.category-card:hover{transform:translateY(-4px)}.category-card:before{content:'';position:absolute;inset:0;background:repeating-linear-gradient(135deg,#ffffff12 0 2px,transparent 2px 9px);opacity:.55}.category-card:after{content:'✦';position:absolute;left:14px;bottom:-27px;font-size:110px;color:#ffffff12}.category-card:nth-child(4n+2){background:linear-gradient(135deg,#654254,#a16c64)}.category-card:nth-child(4n+3){background:linear-gradient(135deg,#52606c,#9b9a8c)}.category-card:nth-child(4n+4){background:linear-gradient(135deg,#234b48,#4d8074)}.category-card>*{position:relative;z-index:1}.category-card .tag{font-size:10px;color:#f3dcae}.category-card h3{font-size:17px;color:white;margin:5px 0}.category-card .go{display:inline-block;margin-top:12px;font-size:11px;color:#f5e3bd}
.about{display:grid;grid-template-columns:1.15fr .85fr;gap:20px;align-items:stretch}.about-copy{background:white;border:1px solid var(--line);border-radius:18px;padding:25px}.about-copy h2{color:var(--navy);margin:0 0 8px}.about-copy p{color:#596579}.about-note{border-radius:18px;background:linear-gradient(135deg,#e9f1ef,#e9edf2);padding:25px;display:flex;flex-direction:column;justify-content:center}.about-note b{font-size:19px;color:var(--navy)}.about-note p{color:#536579}.step-num{width:34px;height:34px;border-radius:12px;background:var(--navy);color:white;display:grid;place-items:center;font-weight:bold}.cta-band{background:linear-gradient(110deg,#e9f2f1,#f3eee3);border:1px solid #d4e5e2;border-radius:19px;padding:25px;display:flex;justify-content:space-between;align-items:center;gap:18px;flex-wrap:wrap}.cta-band h2{margin:0;color:var(--navy)}.cta-band p{margin:4px 0 0;color:var(--muted)}
.product-preview{background:white;border:1px solid var(--line);border-radius:16px;overflow:hidden;box-shadow:0 7px 22px #14263d09}.preview-art{height:95px;background:linear-gradient(135deg,var(--swatch),#fff 160%);position:relative;overflow:hidden}.preview-art:after{content:'';position:absolute;inset:0;background:repeating-linear-gradient(35deg,#ffffff22 0 2px,transparent 2px 7px)}.preview-info{padding:13px}.preview-info h3{font-size:14px;color:var(--navy);margin:3px 0}.code{font-size:10px;color:var(--muted)}.price{font-weight:bold;color:var(--navy)}
.panel,.fabric{margin:15px 0}.catalog-tools{background:white;border:1px solid var(--line);border-radius:16px;padding:14px;margin:16px 0;display:grid;grid-template-columns:1.4fr 1fr 1fr auto;gap:10px;align-items:end}.field{display:grid;gap:4px;margin:7px 0}.field input,.field textarea,.field select,.catalog-tools input,.catalog-tools select{padding:10px 12px;border:1px solid #d6dce4;border-radius:10px;width:100%;font:inherit;background:white;min-width:0}.field textarea{min-height:85px}.muted{color:var(--muted)}.notice{background:#fff5df;padding:12px 15px;border-radius:11px;margin:12px 0;color:#76561c;border:1px solid #f2e2bc}.fabric-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(285px,1fr));gap:16px}.fabric{background:white;border:1px solid var(--line);border-radius:18px;overflow:hidden;box-shadow:0 8px 26px #14263d09;transition:transform .18s,box-shadow .18s}.fabric:hover{transform:translateY(-3px);box-shadow:0 15px 32px #14263d12}.fabric-art{height:125px;background:linear-gradient(130deg,var(--swatch),#fff 150%);position:relative;overflow:hidden}.fabric-art:before{content:'';position:absolute;inset:-20%;background:repeating-linear-gradient(42deg,#ffffff22 0 2px,transparent 2px 8px);transform:rotate(-5deg)}.fabric-art:after{content:'';position:absolute;width:70%;height:190%;left:-15%;top:-45%;background:linear-gradient(90deg,transparent,#ffffff20,transparent);transform:rotate(22deg);animation:clothMove 9s ease-in-out infinite}.fabric-body{padding:17px}.fabric-top{display:flex;justify-content:space-between;gap:10px;align-items:start}.fabric h3{margin:3px 0;color:var(--navy);font-size:17px}.pill{display:inline-block;background:#edf6f5;color:#16746f;padding:3px 9px;border-radius:20px;font-size:10px;white-space:nowrap}.fabric-meta{color:var(--muted);font-size:11px;margin:7px 0}.fabric-price{font-weight:bold;color:var(--navy);font-size:14px}.variant-list{border-top:1px solid var(--line);margin-top:13px;padding-top:10px}.variant-heading{font-size:12px;font-weight:bold;color:#435168;margin-bottom:5px}.variant-row{display:grid;grid-template-columns:minmax(90px,1fr) auto minmax(125px,1.2fr);gap:8px;align-items:center;padding:10px 0;border-bottom:1px dashed var(--line)}.variant-row:last-child{border-bottom:0}.color-name{display:flex;gap:7px;align-items:center;font-size:12px}.dot{width:17px;height:17px;border-radius:50%;border:1px solid #c8cdd4;display:inline-block;flex:none;box-shadow:0 1px 3px #0001}.stock{text-align:center;font-size:11px;color:var(--muted);white-space:nowrap}.stock b{display:block;color:#334155;font-size:12px}.qty-tools{display:flex;align-items:center;gap:4px}.qty-tools input{width:65px;min-width:0;text-align:center;padding:7px 3px;border:1px solid #ccd5df;border-radius:8px;font:inherit}.qty-step{width:27px;height:31px;border:1px solid #d5dce5;background:#f8fafc;border-radius:8px;cursor:pointer;color:var(--navy);font-weight:bold}.add-line{margin-top:7px;width:100%;padding:7px 9px;border:1px solid #cfe2df;background:#eff8f6;color:#16746f;border-radius:9px;cursor:pointer;font-size:11px;font-weight:bold}.add-line.added{background:#e2f3e9;border-color:#a9d8b7;color:#237245}.no-stock{background:#f7f7f8;border-radius:10px;padding:10px;color:var(--muted);font-size:12px}
.table{overflow:auto}table{border-collapse:collapse;width:100%;min-width:700px}th,td{text-align:right;padding:10px;border-bottom:1px solid var(--line)}th{background:#f8fafc}.auth{max-width:760px;margin:24px auto}.auth h1{color:var(--navy)}.empty{text-align:center;padding:35px;color:var(--muted)}
.cart-dock{position:fixed;right:20px;bottom:18px;z-index:50;width:min(430px,calc(100vw - 24px));max-height:52vh;overflow:auto;background:white;border:1px solid #dbe2e9;border-radius:18px;box-shadow:0 18px 55px #1021362b;padding:14px}.cart-head,.cart-foot{display:flex;justify-content:space-between;align-items:center;gap:10px}.cart-head{color:var(--navy);font-weight:bold}.cart-count{background:#eaf4f2;color:#16746f;border-radius:20px;padding:2px 9px;font-size:11px}.cart-empty{color:var(--muted);font-size:11px;padding:9px 0}.cart-items{max-height:170px;overflow:auto;margin:8px 0}.cart-item{display:grid;grid-template-columns:1fr auto auto;gap:8px;align-items:center;padding:6px 0;border-bottom:1px dashed var(--line);font-size:11px}.cart-item small{display:block;color:var(--muted)}.cart-remove{border:0;background:#fff0ee;color:#b42318;border-radius:7px;padding:3px 7px;cursor:pointer}.cart-foot{border-top:1px solid var(--line);padding-top:10px;margin-top:6px}.cart-total{font-weight:bold;color:var(--navy);font-size:13px}.cart-submit{padding:9px 12px;font-size:12px}.footer{background:#102136;color:#dce5ee;padding:34px 5% 18px;margin-top:40px}.footer-grid{max-width:1200px;margin:auto;display:grid;grid-template-columns:1.3fr 1fr 1fr;gap:25px}.footer h3{color:#e4c27d;margin-top:0}.footer p,.footer a{color:#c2cfda}.footer a{display:block;margin:4px 0}.copyright{text-align:center;border-top:1px solid #ffffff20;margin-top:22px;padding-top:13px;color:#aab8c5;font-size:11px}
@keyframes heroShimmer{0%,70%,100%{background-position:200% 0}85%{background-position:-20% 0}}@keyframes clothMove{0%,100%{transform:translateX(-15%) rotate(22deg)}50%{transform:translateX(65%) rotate(22deg)}}
@media(max-width:900px){.catalog-tools{grid-template-columns:1fr 1fr}.hero{min-height:390px}.hero-stamp{display:none}}
@media(max-width:650px){.topbar{justify-content:center}.head{padding:10px 4%;}.nav{gap:10px}.nav a{font-size:11px}.main{padding:14px 12px 50px}.hero{padding:32px 7%;min-height:370px;background-position:43% center}.hero h1{font-size:26px}.hero p{font-size:12px}.hero-points{gap:8px;flex-direction:column}.about{grid-template-columns:1fr}.footer-grid{grid-template-columns:1fr}.catalog-tools{grid-template-columns:1fr}.fabric-grid{grid-template-columns:1fr}.variant-row{grid-template-columns:1fr auto;gap:5px}.variant-row .qty-cell{grid-column:1/-1;display:flex;gap:8px;align-items:center;justify-content:space-between}.qty-tools input{width:82px}.cart-dock{right:10px;bottom:10px;width:calc(100vw - 20px);max-height:46vh}.search-strip{margin-top:-12px}.section{margin:32px 0}}
</style>'''



def normalize_iran_mobile(raw):
    translation = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
    raw = str(raw or '').translate(translation)
    digits = ''.join(ch for ch in raw if ch.isdigit())
    if digits.startswith('0098'):
        digits = digits[4:]
    elif digits.startswith('98') and len(digits) == 12:
        digits = digits[2:]
    if len(digits) == 10 and digits.startswith('9'):
        digits = '0' + digits
    if len(digits) != 11 or not digits.startswith('09'):
        raise ValueError('شماره موبایل معتبر ایران را با ۰۹ وارد کنید.')
    return digits


def send_smsir_otp(mobile, code):
    api_key = os.environ.get('SMSIR_API_KEY', '').strip()
    template_id = int(os.environ.get('SMSIR_TEMPLATE_ID', '139167'))
    parameter = os.environ.get('SMSIR_TEMPLATE_PARAM', 'CODE').strip()
    if not api_key:
        raise RuntimeError('تنظیمات اتصال پیامک هنوز در سامانه ثبت نشده است.')
    if not parameter:
        raise RuntimeError('نام متغیر قالب پیامک تنظیم نشده است.')
    payload = json.dumps({
        'mobile': mobile,
        'templateId': template_id,
        'parameters': [{'name': parameter, 'value': str(code)}]
    }).encode('utf-8')
    req = urllib.request.Request(
        'https://api.sms.ir/v1/send/verify',
        data=payload,
        headers={'Content-Type':'application/json','Accept':'application/json','X-API-KEY':api_key},
        method='POST'
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            result = json.loads(response.read().decode('utf-8', 'replace') or '{}')
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode('utf-8', 'replace')[:500]
        raise RuntimeError('درخواست ارسال پیامک از طرف سرویس‌دهنده پذیرفته نشد. کد خطا: ' + str(exc.code)) from None
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise RuntimeError('ارتباط با سرویس پیامک برقرار نشد؛ کمی بعد دوباره تلاش کنید.') from None
    if result.get('status') != 1:
        msg = str(result.get('message') or 'خطای نامشخص سرویس پیامک')
        raise RuntimeError('ارسال پیامک انجام نشد: ' + msg[:180])
    return result


def otp_registration_page(handler, message=''):
    phone = handler.sess().get('pending_phone', '')
    notice = '<div class="notice">' + esc(message) + '</div>' if message else ''
    body = ('<section class="panel auth"><h1>تأیید شماره موبایل</h1>' + notice +
      '<p class="muted">کد یک‌بارمصرف ارسال‌شده به شماره ' + esc(phone) + ' را وارد کنید. اعتبار کد ۵ دقیقه است.</p>'
      '<form method="post" action="/verify-phone">' + handler.token() +
      '<label class="field">کد تأیید پیامکی<input name="otp" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9۰-۹]{4,8}" maxlength="8" required></label>'
      '<button class="btn">تأیید شماره و ایجاد حساب</button></form>'
      '<form method="post" action="/resend-otp">' + handler.token() + '<button class="btn light">ارسال دوباره کد</button></form>'
      '<p><a href="/register">اصلاح اطلاعات ثبت‌نام</a></p></section>')
    handler.page('تأیید شماره موبایل', body)



def color_hex(name):
    n = (name or '').strip().lower()
    palette = {
        'مشکی':'#202124','سفید':'#f7f7f4','سرمه‌ای':'#17294b','سرمه ای':'#17294b',
        'طوسی روشن':'#c8cbd0','طوسی':'#858b93','خاکستری':'#858b93','قرمز':'#b83a42',
        'زرشکی':'#6e1e35','آبی':'#3d78a8','آبی روشن':'#8fc4df','سبز':'#477b5b',
        'سبز یشمی':'#23675c','کرم':'#d9c9a7','بژ':'#cdbb98','قهوه‌ای':'#76533c',
        'قهوه ای':'#76533c','صورتی':'#d99eae','بنفش':'#795b91','نخودی':'#d8c9a3',
        'طلایی':'#c6a34a','نقره‌ای':'#b8bdc5','نقره ای':'#b8bdc5'
    }
    return palette.get(n, '#9aa4b2')


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def sess(self):
        if hasattr(self, 's'):
            return self.s
        ck = SimpleCookie(self.headers.get('Cookie', ''))
        sid = ck.get('mt_portal').value if ck.get('mt_portal') else None
        if not sid or sid not in SESS:
            sid = secrets.token_urlsafe(24)
            SESS[sid] = {'csrf': secrets.token_urlsafe(20)}
            self.new = sid
        self.sid = sid
        self.s = SESS[sid]
        return self.s

    def sendx(self, body, status=200):
        b = body.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(b)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        if getattr(self, 'new', None):
            self.send_header('Set-Cookie', f'mt_portal={self.new}; Path=/; HttpOnly; SameSite=Lax')
        self.end_headers()
        self.wfile.write(b)

    def redir(self, path):
        self.send_response(303)
        self.send_header('Location', path)
        if getattr(self, 'new', None):
            self.send_header('Set-Cookie', f'mt_portal={self.new}; Path=/; HttpOnly; SameSite=Lax')
        self.end_headers()

    def data(self):
        n = int(self.headers.get('Content-Length', '0'))
        raw = self.rfile.read(n).decode('utf-8', 'replace')
        return {k: v[-1] for k, v in parse_qs(raw, keep_blank_values=True).items()}

    def page(self, title, body, logged=False, scripts=''):
        s = self.sess()
        if logged:
            account_links = '<a href="/my-orders">سفارش‌های من</a><a href="/logout">خروج</a>'
        else:
            account_links = '<a href="/login">ورود مشتری</a><a class="nav-cta" href="/register">ایجاد حساب</a>'
        nav = ('<a href="/">صفحه اصلی</a><a href="/products">کاتالوگ پارچه</a>'
               '<a href="/#about">درباره ما</a><a href="/#how">راهنمای سفارش</a>' + account_links)
        top = '<div class="topbar"><span>MATIN TEXTILE | قماش متین</span><span>انتخاب پارچه، رنگ و ثبت سفارش آنلاین</span></div>'
        head = '<header class="head"><a class="brand" href="/" style="text-decoration:none;color:white"><span class="brand-mark">م</span><span><b>MATIN TEXTILE</b><span>قماش متین</span></span></a><nav class="nav">' + nav + '</nav></header>'
        footer = '''<footer class="footer"><div class="footer-grid">
          <div><h3>MATIN TEXTILE | قماش متین</h3><p>کاتالوگ آنلاین پارچه برای مشاهده مشخصات، انتخاب رنگ‌های دارای موجودی و ثبت درخواست سفارش چندقلمی.</p></div>
          <div><h3>دسترسی سریع</h3><a href="/products">مشاهده کاتالوگ پارچه</a><a href="/register">ایجاد حساب مشتری</a><a href="/login">ورود به حساب</a><a href="/my-orders">پیگیری سفارش‌ها</a></div>
          <div><h3>راهنمای سفارش</h3><p>رنگ و متراژ هر پارچه را انتخاب کنید؛ درخواست شما برای بررسی موجودی و تأیید نهایی به واحد فروش ارسال می‌شود.</p></div>
        </div><div class="copyright">© MATIN TEXTILE — قماش متین | نسخه آزمایشی یکپارچه ۰٫۵</div></footer>'''
        self.sendx('<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="description" content="درگاه مشتریان قماش متین؛ کاتالوگ تصویری پارچه، انتخاب رنگ و ثبت سفارش آنلاین."><meta name="theme-color" content="#14263d"><title>' + esc(title) + ' | قماش متین</title>' + CSS + '</head><body>' + top + head + '<main class="main">' + body + '</main>' + footer + scripts + '</body></html>')

    def customer(self):
        cid = self.sess().get('cid')
        if not cid:
            return None
        c = db()
        r = c.execute('SELECT * FROM customers WHERE id=?', (cid,)).fetchone()
        c.close()
        return r

    def token(self):
        return '<input type="hidden" name="csrf" value="' + esc(self.sess()['csrf']) + '">'

    def check(self, d):
        return hmac.compare_digest(d.get('csrf', ''), self.sess()['csrf'])

    def home(self, cust):
        c = db()
        categories = c.execute("SELECT DISTINCT category FROM products WHERE is_active=1 AND COALESCE(category,'')<>'' ORDER BY category LIMIT 10").fetchall()
        count = c.execute('SELECT COUNT(*) FROM products WHERE is_active=1').fetchone()[0]
        products = c.execute('SELECT id,code,name,category,color,unit_price FROM products WHERE is_active=1 ORDER BY id DESC LIMIT 4').fetchall()
        c.close()
        category_cards = ''.join(
            '<a class="category-card" href="/products?category=' + quote(str(x['category'])) + '"><span class="tag">کالکشن پارچه</span><h3>' + esc(x['category']) + '</h3><p>مشاهده مدل‌ها و رنگ‌های موجود</p><span class="go">مشاهده محصولات ←</span></a>'
            for x in categories
        )
        previews = ''.join(
            '<article class="product-preview"><div class="preview-art" style="--swatch:' + color_hex(x['color']) + '"></div><div class="preview-info"><small class="code">' + esc(x['code']) + '</small><h3>' + esc(x['name']) + '</h3><div class="muted" style="font-size:11px">' + esc(x['category'] or 'پارچه') + '</div><div class="price">' + money(x['unit_price']) + ' تومان / متر</div></div></article>'
            for x in products
        )
        auth_actions = ('<a class="btn gold" href="/products">مشاهده کاتالوگ و سفارش</a><a class="btn outline" href="/my-orders">پیگیری سفارش‌های من</a>' if cust else '<a class="btn gold" href="/products">شروع انتخاب پارچه</a><a class="btn outline" href="/register">ایجاد حساب مشتری</a><a class="btn outline" href="/login">ورود مشتری</a>')
        body = '''<section class="hero"><div class="hero-copy"><div class="eyebrow">MATIN TEXTILE · قماش متین</div>
          <h1>پارچه دلخواهتان را پیدا کنید؛ رنگ را انتخاب کنید، متراژ را سفارش دهید.</h1>
          <p>به فروشگاه آنلاین قماش متین خوش آمدید. کاتالوگ پارچه‌ها را ببینید، رنگ‌های دارای موجودی را با یک کلیک انتخاب کنید و چند قلم کالا را در یک درخواست سفارش ثبت کنید.</p>
          <div class="actions">''' + auth_actions + '''</div>
          <div class="hero-points"><span>کاتالوگ و دسته‌بندی محصولات</span><span>انتخاب رنگ و متراژ هر رنگ</span><span>پیگیری درخواست و فاکتور</span></div>
          </div><div class="hero-stamp">انتخاب هوشمند پارچه · سفارش آسان</div></section>
        <form class="search-strip" action="/products" method="get"><input name="q" placeholder="نام پارچه، کد محصول یا نوع الیاف را جست‌وجو کنید…"><button class="btn">جست‌وجوی پارچه</button></form>
        <section class="section"><div class="section-head"><div class="eyebrow">SHOP BY CATEGORY</div><h2>از کدام گروه پارچه دیدن می‌کنید؟</h2><p>برای ورود به هر گروه، روی کارت آن کلیک کنید.</p></div><div class="category-grid">''' + (category_cards or '<div class="panel">دسته‌بندی محصولی هنوز ثبت نشده است.</div>') + '''</div></section>
        <section class="section"><div class="section-head"><div class="eyebrow">LATEST COLLECTION</div><h2>نگاهی به محصولات کاتالوگ</h2><p>برای مشاهده رنگ‌ها، موجودی و انتخاب متراژ وارد کاتالوگ شوید.</p></div><div class="product-preview-grid">''' + (previews or '<div class="panel">محصول فعالی ثبت نشده است.</div>') + '''</div><div style="text-align:center;margin-top:20px"><a class="btn" href="/products">مشاهده همه محصولات</a></div></section>
        <section class="section"><div class="section-head"><div class="eyebrow">خدمات درگاه مشتریان</div><h2>خرید و سفارش در چند قدم ساده</h2><p>به‌جای فرم‌های طولانی، بیشتر انتخاب‌ها با کلیک انجام می‌شود.</p></div>
          <div class="feature-grid"><article class="feature"><div class="symbol">▦</div><h3>کاتالوگ منظم</h3><p>جست‌وجو و فیلتر پارچه‌ها بر اساس نام، کد و دسته‌بندی.</p></article>
          <article class="feature"><div class="symbol">◉</div><h3>انتخاب رنگ با کلیک</h3><p>نمونه رنگ‌ها و موجودی هر رنگ را جداگانه ببینید.</p></article>
          <article class="feature"><div class="symbol">＋</div><h3>سبد سفارش چندقلمی</h3><p>چند پارچه و چند رنگ را به یک سبد اضافه کنید.</p></article>
          <article class="feature"><div class="symbol">✓</div><h3>پیگیری سفارش</h3><p>وضعیت بررسی درخواست و فاکتور را در حساب خود ببینید.</p></article></div></section>
        <section class="section about" id="about"><div class="about-copy"><div class="eyebrow">درباره ما</div><h2>قماش متین؛ انتخابی ساده‌تر برای فعالان صنعت پارچه</h2>
          <p>MATIN TEXTILE با نام فارسی «قماش متین»، بستری برای معرفی محصولات پارچه، مشاهده رنگ‌های موجود و ثبت و پیگیری سفارش مشتریان فراهم می‌کند.</p>
          <p>در این درگاه می‌توانید اطلاعات هر محصول را بررسی کنید، رنگ و متراژ موردنیاز را انتخاب کنید و اقلام مختلف را در یک درخواست برای بررسی واحد فروش بفرستید.</p></div>
          <aside class="about-note"><b>انتخاب راحت‌تر، اطلاعات روشن‌تر</b><p>کاتالوگ و سبد سفارش به‌گونه‌ای طراحی شده‌اند که مشتری با چند کلیک محصول و رنگ دلخواهش را انتخاب کند.</p><span class="pill">''' + str(count) + ''' محصول فعال در کاتالوگ فعلی</span></aside></section>
        <section class="section" id="how"><div class="section-head"><div class="eyebrow">راهنمای سفارش</div><h2>چطور سفارش خود را ثبت کنید؟</h2></div>
          <div class="steps"><article class="step"><div class="step-num">۱</div><h3>ورود یا ایجاد حساب</h3><p>برای ثبت نهایی سفارش، وارد حساب مشتری شوید.</p></article>
          <article class="step"><div class="step-num">۲</div><h3>انتخاب محصول و رنگ</h3><p>در کاتالوگ روی رنگ دلخواه کلیک کنید.</p></article>
          <article class="step"><div class="step-num">۳</div><h3>تعیین متراژ</h3><p>متراژ را وارد کنید و به سبد سفارش بیفزایید.</p></article>
          <article class="step"><div class="step-num">۴</div><h3>ارسال و پیگیری</h3><p>درخواست را یکجا بفرستید و وضعیت آن را پیگیری کنید.</p></article></div></section>
        <section class="section"><div class="cta-band"><div><h2>برای انتخاب پارچه آماده‌اید؟</h2><p>همین حالا کاتالوگ قماش متین را ببینید و سبد سفارش خود را بسازید.</p></div><a class="btn" href="/products">ورود به فروشگاه</a></div></section>'''
        self.page('فروشگاه آنلاین قماش متین', body, bool(cust))

    def product_catalog(self, cust):
        query = parse_qs(urlparse(self.path).query)
        q = (query.get('q', [''])[0] or '').strip()
        category = (query.get('category', [''])[0] or '').strip()
        sort = (query.get('sort', ['recommended'])[0] or 'recommended').strip()
        pending_cart = self.sess().get('pending_cart', {}) or {}
        c = db()
        categories = c.execute("SELECT DISTINCT category FROM products WHERE is_active=1 AND COALESCE(category,'')<>'' ORDER BY category").fetchall()
        sql = 'SELECT * FROM products WHERE is_active=1'
        args = []
        if category:
            sql += ' AND category=?'; args.append(category)
        if q:
            sql += ' AND (name LIKE ? OR code LIKE ? OR COALESCE(fiber,\'\') LIKE ?)'
            term = '%' + q + '%'; args.extend([term, term, term])
        order = {'price_low':'unit_price ASC, name', 'price_high':'unit_price DESC, name', 'newest':'id DESC', 'recommended':'category, name, id'}.get(sort, 'category, name, id')
        sql += ' ORDER BY ' + order
        products = c.execute(sql, args).fetchall()
        cards = []
        for p in products:
            variants = c.execute('''SELECT d.id dye_lot_id, COALESCE(d.color,p.color,'رنگ ثبت‌نشده') color,
                    COALESCE(SUM(r.length_m),0) stock, d.code lot_codes
                FROM dye_lots d JOIN rolls r ON r.dye_lot_id=d.id JOIN products p ON p.id=d.product_id
                WHERE d.product_id=? AND r.product_id=? AND r.status='available'
                GROUP BY d.id, COALESCE(d.color,p.color,'رنگ ثبت‌نشده'), d.code
                HAVING COALESCE(SUM(r.length_m),0)>0 ORDER BY color, d.code''', (p['id'], p['id'])).fetchall()
            null_stock = c.execute("SELECT COALESCE(SUM(length_m),0) FROM rolls WHERE product_id=? AND dye_lot_id IS NULL AND status='available'", (p['id'],)).fetchone()[0]
            if null_stock > 0:
                variants = list(variants) + [{'dye_lot_id': 0, 'color': p['color'] or 'رنگ ثبت‌نشده', 'stock': null_stock, 'lot_codes': ''}]
            variant_html = ''
            for v in variants:
                variant_id = int(v['dye_lot_id'] or 0)
                field = f'qty_{p["id"]}_{variant_id}'
                input_id = f'ui_{p["id"]}_{variant_id}'
                hidden_id = f'hidden_{p["id"]}_{variant_id}'
                initial = pending_cart.get(field, '')
                lot_label = ('سری رنگرزی: ' + str(v['lot_codes'])) if v.get('lot_codes') else 'موجودی بدون سری رنگرزی'
                variant_html += '<div class="variant-row"><div><div class="color-name"><i class="dot" style="background:' + color_hex(v['color']) + '"></i><b>' + esc(v['color']) + '</b></div><small class="muted">' + esc(lot_label) + '</small></div>'
                variant_html += '<div class="stock"><b>' + esc(round(float(v['stock']), 1)) + '</b>متر موجود</div>'
                variant_html += '<div class="qty-cell"><div class="qty-tools"><button type="button" class="qty-step" data-target="' + input_id + '" data-step="-0.5" aria-label="کاهش متراژ">−</button><input class="qty-ui" id="' + input_id + '" type="number" min="0.5" step="0.5" max="' + esc(v['stock']) + '" value="' + esc(initial) + '" placeholder="متر" data-key="' + field + '" data-hidden="' + hidden_id + '" data-product="' + esc(p['name']) + '" data-color="' + esc(v['color']) + '" data-price="' + esc(p['unit_price']) + '" data-stock="' + esc(v['stock']) + '"><button type="button" class="qty-step" data-target="' + input_id + '" data-step="0.5" aria-label="افزایش متراژ">＋</button></div>'
                variant_html += '<input type="hidden" id="' + hidden_id + '" name="' + field + '" value="' + esc(initial) + '"><button type="button" class="add-line" data-input="' + input_id + '">＋ افزودن این رنگ به سبد</button></div></div>'
            if not variants:
                variant_html = '<div class="no-stock">در حال حاضر موجودی قابل سفارش برای این محصول ثبت نشده است.</div>'
            art_color = color_hex(p['color'])
            card = '<article class="fabric"><div class="fabric-art" style="--swatch:' + art_color + '"></div><div class="fabric-body"><div class="fabric-top"><div><small class="code">' + esc(p['code']) + '</small><h3>' + esc(p['name']) + '</h3></div><span class="pill">' + esc(p['category'] or 'پارچه') + '</span></div><p class="fabric-meta">الیاف: ' + esc(p['fiber'] or 'ثبت نشده') + ' &nbsp; | &nbsp; عرض: ' + esc(p['width_cm'] or '—') + ' سانتی‌متر</p><div class="fabric-price">' + money(p['unit_price']) + ' تومان <small class="muted">برای هر متر</small></div><div class="variant-list"><div class="variant-heading">رنگ‌ها و متراژ قابل سفارش</div>' + variant_html + '</div></div></article>'
            cards.append(card)
        c.close()
        category_options = '<option value="">همه دسته‌ها</option>' + ''.join('<option value="' + esc(x['category']) + '"' + (' selected' if x['category'] == category else '') + '>' + esc(x['category']) + '</option>' for x in categories)
        sort_options = ''.join('<option value="' + val + '"' + (' selected' if sort == val else '') + '>' + label + '</option>' for val,label in [('recommended','پیشنهادی'),('newest','جدیدترین'),('price_low','ارزان‌ترین'),('price_high','گران‌ترین')])
        tools = '<form class="catalog-tools" method="get" action="/products"><label class="field">جست‌وجوی محصول<input name="q" value="' + esc(q) + '" placeholder="نام یا کد پارچه"></label><label class="field">دسته‌بندی<select name="category">' + category_options + '</select></label><label class="field">مرتب‌سازی<select name="sort">' + sort_options + '</select></label><button class="btn">اعمال فیلتر</button></form>'
        order_form = '<form method="post" action="/cart-submit" id="orderForm">' + self.token() + '<div class="notice">رنگ موردنظر را انتخاب کنید، متراژ را با دکمه‌های + و − تنظیم کنید و «افزودن به سبد» را بزنید. می‌توانید چند پارچه و چند رنگ را هم‌زمان سفارش دهید. موجودی هنگام تأیید نهایی دوباره کنترل می‌شود.</div><div class="fabric-grid">' + (''.join(cards) or '<div class="panel empty">محصولی با این جست‌وجو یا فیلتر پیدا نشد. فیلترها را تغییر دهید.</div>') + '</div><section class="panel" style="margin-top:20px"><label class="field">توضیحات تکمیلی سفارش (اختیاری)<textarea name="notes" id="orderNotes" placeholder="مثلاً زمان موردنیاز یا توضیح تکمیلی">' + esc(self.sess().get('pending_notes', '')) + '</textarea></label><small class="muted">ثبت درخواست به معنی تأیید نهایی فروش یا پرداخت نیست؛ واحد فروش درخواست را بررسی می‌کند.</small></section>'
        order_form += '''<aside class="cart-dock" id="cartDock"><div class="cart-head"><span>سبد سفارش شما</span><span class="cart-count" id="cartCount">۰ قلم</span></div><div id="cartItems" class="cart-items"><div class="cart-empty">هنوز محصولی به سبد اضافه نشده است.</div></div><div class="cart-foot"><div><small class="muted">جمع تقریبی سفارش</small><div class="cart-total" id="cartTotal">۰ تومان</div></div><button class="btn cart-submit" id="checkoutBtn">ادامه و ثبت درخواست ←</button></div></aside></form>'''
        body = '<section class="section"><div class="section-head"><div class="eyebrow">MATIN TEXTILE · ONLINE CATALOG</div><h1>کاتالوگ پارچه‌ها</h1><p>محصول را ببینید، رنگ و متراژ دلخواه را انتخاب کنید و سبد سفارش بسازید.</p></div>' + tools + order_form + '</section>'
        logged_js = 'true' if cust else 'false'
        scripts = r'''<script>
(()=>{
 const loggedIn = ''' + logged_js + r''';
 const form = document.getElementById('orderForm'); if(!form) return;
 const cart = new Map();
 const countEl=document.getElementById('cartCount'), itemsEl=document.getElementById('cartItems'), totalEl=document.getElementById('cartTotal');
 const fmt=n=>new Intl.NumberFormat('fa-IR').format(Math.round(n||0));
 function inputFor(key){return document.querySelector('.qty-ui[data-key="'+key+'"]')}
 function addLine(input, showFeedback=true){
   const qty=parseFloat(input.value||'0'), stock=parseFloat(input.dataset.stock||'0'), key=input.dataset.key;
   const hidden=document.getElementById(input.dataset.hidden);
   if(!qty || qty<=0){ if(showFeedback) alert('لطفاً متراژ معتبر وارد کنید.'); return false; }
   if(qty>stock+0.0001){alert('متراژ درخواستی از موجودی این رنگ بیشتر است.');return false;}
   const item={key,qty,name:input.dataset.product,color:input.dataset.color,price:parseInt(input.dataset.price||'0',10),stock};
   cart.set(key,item); if(hidden) hidden.value=String(qty);
   const btn=document.querySelector('.add-line[data-input="'+input.id+'"]'); if(btn){btn.classList.add('added');btn.textContent='✓ افزوده شد · ویرایش متراژ';}
   render(); return true;
 }
 function render(){
   const all=[...cart.values()]; const total=all.reduce((s,x)=>s+x.qty*x.price,0); const meters=all.reduce((s,x)=>s+x.qty,0);
   countEl.textContent=fmt(all.length)+' قلم · '+fmt(meters)+' متر'; totalEl.textContent=fmt(total)+' تومان';
   if(!all.length){itemsEl.innerHTML='<div class="cart-empty">هنوز محصولی به سبد اضافه نشده است. از کارت محصولات رنگ و متراژ را انتخاب کنید.</div>';return;}
   itemsEl.innerHTML=all.map(x=>'<div class="cart-item"><div><b>'+escapeHtml(x.name)+'</b><small>'+escapeHtml(x.color)+' · '+fmt(x.qty)+' متر</small></div><b>'+fmt(x.qty*x.price)+' تومان</b><button type="button" class="cart-remove" data-remove="'+x.key+'">حذف</button></div>').join('');
 }
 function escapeHtml(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
 document.querySelectorAll('.add-line').forEach(btn=>btn.addEventListener('click',()=>{const input=document.getElementById(btn.dataset.input);if(input)addLine(input);}));
 document.querySelectorAll('.qty-step').forEach(btn=>btn.addEventListener('click',()=>{const input=document.getElementById(btn.dataset.target);if(!input)return;const step=parseFloat(btn.dataset.step||'0.5');let v=parseFloat(input.value||'0');v=Math.max(0,Math.round((v+step)*10)/10);input.value=v?String(v):'';if(cart.has(input.dataset.key)){if(v<=0){cart.delete(input.dataset.key);document.getElementById(input.dataset.hidden).value='';const b=document.querySelector('.add-line[data-input="'+input.id+'"]');if(b){b.classList.remove('added');b.textContent='＋ افزودن این رنگ به سبد';}render();}else if(v<=parseFloat(input.dataset.stock||'0'))addLine(input,false);}}));
 document.querySelectorAll('.qty-ui').forEach(input=>input.addEventListener('change',()=>{if(cart.has(input.dataset.key)){if(parseFloat(input.value||'0')>0)addLine(input,false);else{cart.delete(input.dataset.key);document.getElementById(input.dataset.hidden).value='';const b=document.querySelector('.add-line[data-input="'+input.id+'"]');if(b){b.classList.remove('added');b.textContent='＋ افزودن این رنگ به سبد';}render();}}}));
 itemsEl.addEventListener('click',e=>{const btn=e.target.closest('[data-remove]');if(!btn)return;const key=btn.dataset.remove;cart.delete(key);const input=inputFor(key);if(input){input.value='';document.getElementById(input.dataset.hidden).value='';const b=document.querySelector('.add-line[data-input="'+input.id+'"]');if(b){b.classList.remove('added');b.textContent='＋ افزودن این رنگ به سبد';}}render();});
 document.querySelectorAll('.qty-ui').forEach(input=>{if(parseFloat(input.value||'0')>0)addLine(input,false);});
 form.addEventListener('submit',e=>{
   if(!cart.size){e.preventDefault();alert('سبد سفارش خالی است؛ ابتدا حداقل یک رنگ و متراژ را اضافه کنید.');return;}
   if(!loggedIn){e.preventDefault();alert('برای نهایی‌کردن درخواست، ابتدا وارد حساب مشتری شوید. سبد شما حفظ می‌شود.');form.submit();return;}
 });
 render();
})();
</script>'''
        self.page('کاتالوگ و ثبت سفارش', body, bool(cust), scripts)

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith('/static/'):
            name = path[len('/static/'): ]
            target = (BASE / 'static' / name).resolve()
            static_root = (BASE / 'static').resolve()
            if target.parent != static_root or not target.is_file():
                self.sendx('فایل پیدا نشد.', 404); return
            data = target.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', mimetypes.guess_type(str(target))[0] or 'application/octet-stream')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'public, max-age=86400')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers(); self.wfile.write(data); return
        cust = self.customer()
        if path == '/logout':
            self.sess().pop('cid', None)
            self.redir('/')
            return
        if path == '/':
            self.home(cust)
            return
        if path == '/products':
            self.product_catalog(cust)
            return
        if path == '/register':
            fields = [('نام / نام فروشگاه','name','required'),('شماره موبایل ایران','phone','type="tel" inputmode="tel" placeholder="0912xxxxxxx" required'),('نام کاربری','username','required'),('گذرواژه (حداقل ۸ نویسه)','password','type="password" minlength="8" required'),('ایمیل','email','type="email"'),('شهر','city',''),('نشانی','address','')]
            html_fields = ''.join('<label class="field">' + lab + '<input name="' + key + '" ' + req + '></label>' for lab,key,req in fields)
            self.page('ایجاد حساب مشتری', '<section class="panel auth"><h1>ایجاد حساب مشتری</h1><p class="muted">پس از واردکردن اطلاعات، کد تأیید به شماره موبایل شما ارسال می‌شود و حساب بعد از تأیید ساخته خواهد شد.</p><form method="post">' + self.token() + '<div class="grid">' + html_fields + '</div><button class="btn">ارسال کد تأیید</button></form></section>')
            return
        if path == '/verify-phone':
            if not self.sess().get('pending_phone'):
                self.redir('/register'); return
            otp_registration_page(self)
            return
        if path == '/login':
            cart_notice = '<div class="notice">سبد انتخابی شما حفظ شده است؛ پس از ورود، به کاتالوگ برمی‌گردید تا درخواست را نهایی کنید.</div>' if self.sess().get('pending_cart') else ''
            self.page('ورود مشتری', '<section class="panel auth"><h1>ورود به حساب مشتری</h1>' + cart_notice + '<p class="muted">برای ثبت سفارش و پیگیری درخواست‌های قبلی وارد حساب خود شوید.</p><form method="post">' + self.token() + '<label class="field">نام کاربری<input name="username" autocomplete="username" required></label><label class="field">گذرواژه<input name="password" type="password" autocomplete="current-password" required></label><button class="btn">ورود</button></form><p>حساب ندارید؟ <a href="/register">ایجاد حساب مشتری</a></p></section>')
            return
        if path == '/my-orders' and not cust:
            self.redir('/login'); return
        if path == '/my-orders' and cust:
            c = db()
            web_orders = c.execute('''SELECT w.*, i.invoice_no, i.id invoice_id, i.total
                FROM portal_web_orders w LEFT JOIN orders o ON o.id=w.order_id
                LEFT JOIN invoices i ON i.order_id=o.id WHERE w.customer_id=? ORDER BY w.id DESC''', (cust['id'],)).fetchall()
            legacy = c.execute('''SELECT pr.*,p.name product,i.invoice_no,i.id invoice_id
                FROM portal_requests pr JOIN products p ON p.id=pr.product_id
                LEFT JOIN orders o ON o.id=pr.order_id LEFT JOIN invoices i ON i.order_id=o.id
                WHERE pr.customer_id=? ORDER BY pr.id DESC''', (cust['id'],)).fetchall()
            rows = ''
            for r in web_orders:
                items = c.execute('''SELECT p.name, wi.color, wi.quantity_m FROM portal_web_order_items wi
                    JOIN products p ON p.id=wi.product_id WHERE wi.web_order_id=? ORDER BY wi.id''', (r['id'],)).fetchall()
                summary = '<br>'.join(esc(x['name']) + ' — ' + esc(x['color']) + ' — ' + esc(x['quantity_m']) + ' متر' for x in items)
                status = {'pending':'در انتظار بررسی','approved':'تأیید و نهایی‌شده','rejected':'ردشده'}.get(r['status'], r['status'])
                invoice = '<a class="btn" href="/invoice?id=' + str(r['invoice_id']) + '">مشاهده فاکتور ' + esc(r['invoice_no']) + '</a>' if r['invoice_id'] else 'پس از تأیید صادر می‌شود'
                rows += '<tr><td>' + esc(r['request_no']) + '</td><td>' + summary + '</td><td>' + status + '</td><td>' + invoice + '</td></tr>'
            for r in legacy:
                status = {'pending':'در انتظار بررسی','approved':'تأییدشده','rejected':'ردشده'}.get(r['status'], r['status'])
                invoice = '<a class="btn" href="/invoice?id=' + str(r['invoice_id']) + '">مشاهده فاکتور</a>' if r['invoice_id'] else '—'
                rows += '<tr><td>' + esc(r['request_no']) + '</td><td>' + esc(r['product']) + ' — ' + esc(r['quantity_m']) + ' متر</td><td>' + status + '</td><td>' + invoice + '</td></tr>'
            c.close()
            if not rows:
                rows = '<tr><td colspan="4" class="empty">هنوز سفارشی ثبت نکرده‌اید. <a href="/products">مشاهده کاتالوگ پارچه</a></td></tr>'
            self.page('سفارش‌های من', '<h1>سفارش‌ها و درخواست‌های من</h1><section class="panel"><div class="table"><table><tr><th>شماره درخواست</th><th>اقلام سفارش</th><th>وضعیت</th><th>فاکتور</th></tr>' + rows + '</table></div></section>', True)
            return
        if path == '/invoice' and not cust:
            self.redir('/login'); return
        if path == '/invoice' and cust:
            try:
                iid = int(parse_qs(urlparse(self.path).query).get('id', ['0'])[0])
            except Exception:
                iid = 0
            c = db()
            inv = c.execute('''SELECT i.*, c.name customer, o.customer_id,
                COALESCE((SELECT SUM(amount) FROM payments WHERE invoice_id=i.id AND status='cleared'),0) paid
                FROM invoices i JOIN orders o ON o.id=i.order_id JOIN customers c ON c.id=o.customer_id
                WHERE i.id=? AND o.customer_id=?''', (iid, cust['id'])).fetchone()
            lines = c.execute('''SELECT oi.*, p.code, p.name, COALESCE(d.color,p.color,'—') color
                FROM order_items oi JOIN products p ON p.id=oi.product_id
                LEFT JOIN rolls r ON r.id=oi.roll_id LEFT JOIN dye_lots d ON d.id=r.dye_lot_id
                WHERE oi.order_id=(SELECT order_id FROM invoices WHERE id=?) ORDER BY oi.id''', (iid,)).fetchall() if inv else []
            c.close()
            if inv:
                trs = ''.join('<tr><td>' + esc(x['code']) + ' — ' + esc(x['name']) + '</td><td>' + esc(x['color']) + '</td><td>' + esc(x['quantity_m']) + '</td><td>' + money(x['unit_price']) + '</td><td>' + money(x['total']) + '</td></tr>' for x in lines)
                body = '<section class="panel"><h1>فاکتور ' + esc(inv['invoice_no']) + '</h1><p>مشتری: ' + esc(inv['customer']) + '</p><div class="table"><table><tr><th>پارچه</th><th>رنگ</th><th>متراژ</th><th>قیمت هر متر</th><th>جمع</th></tr>' + trs + '</table></div><h2>مبلغ کل: ' + money(inv['total']) + ' تومان</h2><p>پرداخت وصول‌شده: ' + money(inv['paid']) + ' تومان</p><p>مانده: ' + money(int(inv['total'])-int(inv['paid'])) + ' تومان</p><p>وضعیت: ' + esc(inv['status']) + '</p><button class="btn" onclick="window.print()">چاپ فاکتور</button></section>'
            else:
                body = '<section class="panel">فاکتور پیدا نشد.</section>'
            self.page('فاکتور', body, True)
            return
        if path == '/admin':
            if not self.sess().get('admin'):
                self.page('ورود مدیر', '<section class="panel auth"><h1>ورود مدیر برای بررسی سفارش‌ها</h1><form method="post" action="/admin-login">' + self.token() + '<label class="field">نام کاربری<input name="username" value="admin"></label><label class="field">گذرواژه<input name="password" type="password" required></label><button class="btn">ورود مدیر</button></form><p class="muted">از همان نام کاربری و گذرواژه پنل مدیریت استفاده کنید.</p></section>', bool(cust))
                return
            c = db()
            web_orders = c.execute('''SELECT w.*,c.name customer,c.phone FROM portal_web_orders w
                JOIN customers c ON c.id=w.customer_id ORDER BY CASE w.status WHEN 'pending' THEN 0 ELSE 1 END,w.id DESC''').fetchall()
            trs = ''
            for r in web_orders:
                items = c.execute('''SELECT wi.*,p.name FROM portal_web_order_items wi JOIN products p ON p.id=wi.product_id
                    WHERE wi.web_order_id=? ORDER BY wi.id''', (r['id'],)).fetchall()
                summary = '<br>'.join(esc(x['name']) + ' / ' + esc(x['color']) + ' / ' + esc(x['quantity_m']) + ' متر' for x in items)
                total = sum(float(x['quantity_m']) * int(x['unit_price']) for x in items)
                actions = '—'
                if r['status'] == 'pending':
                    actions = '<form method="post" action="/web-review">' + self.token() + '<input type="hidden" name="rid" value="' + str(r['id']) + '"><button class="btn">تأیید و صدور یک فاکتور</button></form><form method="post" action="/web-review">' + self.token() + '<input type="hidden" name="rid" value="' + str(r['id']) + '"><input type="hidden" name="decision" value="reject"><button class="btn red">رد درخواست</button></form>'
                status = {'pending':'در انتظار بررسی','approved':'تأییدشده','rejected':'ردشده'}.get(r['status'], r['status'])
                trs += '<tr><td>' + esc(r['request_no']) + '</td><td>' + esc(r['customer']) + '<br>' + esc(r['phone']) + '</td><td>' + summary + '</td><td>' + money(total) + ' تومان</td><td>' + status + '</td><td>' + actions + '</td></tr>'
            legacy = c.execute('''SELECT pr.*,c.name customer,c.phone,p.name product FROM portal_requests pr
                JOIN customers c ON c.id=pr.customer_id JOIN products p ON p.id=pr.product_id
                ORDER BY CASE pr.status WHEN 'pending' THEN 0 ELSE 1 END,pr.id DESC''').fetchall()
            legacy_rows = ''
            for r in legacy:
                old_actions = '—'
                if r['status'] == 'pending':
                    old_actions = '<form method="post" action="/review">' + self.token() + '<input type="hidden" name="rid" value="' + str(r['id']) + '"><button class="btn">تأیید و صدور فاکتور</button></form><form method="post" action="/review">' + self.token() + '<input type="hidden" name="rid" value="' + str(r['id']) + '"><input type="hidden" name="decision" value="reject"><button class="btn red">رد</button></form>'
                legacy_rows += '<tr><td>' + esc(r['request_no']) + '</td><td>' + esc(r['customer']) + '</td><td>' + esc(r['product']) + ' — ' + esc(r['quantity_m']) + ' متر</td><td>' + esc(r['status']) + '</td><td>' + old_actions + '</td></tr>'
            c.close()
            body = '<h1>مدیریت درخواست‌های پرتال مشتریان</h1><p class="notice">در سفارش‌های چندقلمی، با تأیید مدیر تمام اقلام در یک سفارش اصلی ثبت می‌شوند و یک فاکتور شامل همه ردیف‌ها صادر می‌شود. موجودی هر رنگ از رول‌های همان رنگ کسر خواهد شد.</p><section class="panel"><h2>درخواست‌های چندقلمی جدید</h2><div class="table"><table><tr><th>شماره</th><th>مشتری</th><th>اقلام و رنگ‌ها</th><th>جمع تقریبی</th><th>وضعیت</th><th>عملیات</th></tr>' + (trs or '<tr><td colspan="6" class="empty">درخواست جدیدی ثبت نشده است.</td></tr>') + '</table></div></section><section class="panel"><h2>درخواست‌های قدیمی نسخه آزمایشی</h2><div class="table"><table><tr><th>شماره</th><th>مشتری</th><th>محصول</th><th>وضعیت</th><th>عملیات</th></tr>' + (legacy_rows or '<tr><td colspan="5">موردی وجود ندارد.</td></tr>') + '</table></div></section>'
            self.page('مدیریت درخواست‌ها', body, bool(cust))
            return
        self.page('یافت نشد', '<section class="panel">صفحه موردنظر پیدا نشد. <a href="/">بازگشت به صفحه اصلی</a></section>', bool(cust))

    def do_POST(self):
        path = urlparse(self.path).path
        d = self.data()
        s = self.sess()
        if not self.check(d):
            self.sendx('درخواست نامعتبر است. صفحه را تازه‌سازی کنید.', 403)
            return
        if path == '/register':
            name = d.get('name', '').strip()
            username = d.get('username', '').strip().lower()
            password = d.get('password', '')
            try:
                phone = normalize_iran_mobile(d.get('phone', ''))
            except ValueError as exc:
                self.page('شماره موبایل نامعتبر', '<section class="panel"><div class="notice">' + esc(str(exc)) + '</div><a href="/register">بازگشت</a></section>')
                return
            if not name or not username or len(password) < 8:
                self.page('خطا', '<section class="panel">نام و نام کاربری لازم است و گذرواژه باید حداقل ۸ نویسه باشد.</section>')
                return
            c = db()
            try:
                if c.execute('SELECT 1 FROM portal_accounts WHERE username=?', (username,)).fetchone():
                    raise ValueError('این نام کاربری قبلاً ثبت شده است.')
                if c.execute('SELECT 1 FROM customers WHERE phone=?', (phone,)).fetchone():
                    raise ValueError('برای این شماره موبایل قبلاً حسابی ثبت شده است؛ از ورود مشتری استفاده کنید.')
                now = time.time()
                existing = c.execute('SELECT last_sent_at FROM portal_registration_otps WHERE phone=?', (phone,)).fetchone()
                if existing and now - float(existing['last_sent_at']) < 60:
                    raise ValueError('برای ارسال دوباره کد، حداقل ۶۰ ثانیه صبر کنید.')
                otp = str(secrets.randbelow(900000) + 100000)
                payload_data = {
                    'name': name, 'username': username, 'password_hash': hashpw(password),
                    'phone': phone, 'email': d.get('email','').strip(),
                    'city': d.get('city','').strip(), 'address': d.get('address','').strip()
                }
                c.execute('''INSERT INTO portal_registration_otps(phone,code_hash,payload_json,expires_at,attempts,last_sent_at,created_at)
                    VALUES(?,?,?,?,0,?,?) ON CONFLICT(phone) DO UPDATE SET
                    code_hash=excluded.code_hash,payload_json=excluded.payload_json,expires_at=excluded.expires_at,
                    attempts=0,last_sent_at=excluded.last_sent_at,created_at=excluded.created_at''',
                    (phone, hashpw(otp), json.dumps(payload_data, ensure_ascii=False), now+300, now, datetime.now().isoformat()))
                c.commit()
                send_smsir_otp(phone, otp)
                s['pending_phone'] = phone
                otp_registration_page(self, 'کد تأیید ارسال شد. پیامک را بررسی کنید.')
            except ValueError as exc:
                c.rollback()
                self.page('ثبت‌نام انجام نشد', '<section class="panel"><div class="notice">' + esc(str(exc)) + '</div><a href="/register">بازگشت</a></section>')
            except RuntimeError as exc:
                c.rollback()
                c.execute('DELETE FROM portal_registration_otps WHERE phone=?', (phone,))
                c.commit()
                self.page('ارسال پیامک ناموفق بود', '<section class="panel"><div class="notice">' + esc(str(exc)) + '</div><a href="/register">تلاش دوباره</a></section>')
            finally:
                c.close()
            return
        if path == '/verify-phone':
            phone = s.get('pending_phone')
            if not phone:
                self.redir('/register'); return
            code = ''.join(ch for ch in str(d.get('otp','')) if ch.isdigit())
            c = db()
            try:
                c.execute('BEGIN IMMEDIATE')
                row = c.execute('SELECT * FROM portal_registration_otps WHERE phone=?', (phone,)).fetchone()
                if not row:
                    raise ValueError('درخواست تأیید پیدا نشد؛ ثبت‌نام را دوباره آغاز کنید.')
                if time.time() > float(row['expires_at']):
                    c.execute('DELETE FROM portal_registration_otps WHERE phone=?', (phone,))
                    c.commit()
                    raise ValueError('اعتبار کد تمام شده است؛ دوباره ثبت‌نام کنید.')
                if int(row['attempts']) >= 5:
                    raise ValueError('تعداد تلاش مجاز تمام شده است؛ دوباره کد درخواست کنید.')
                if not verify(code, row['code_hash']):
                    c.execute('UPDATE portal_registration_otps SET attempts=attempts+1 WHERE phone=?', (phone,))
                    c.commit()
                    otp_registration_page(self, 'کد واردشده صحیح نیست. دوباره بررسی کنید.')
                    return
                payload_data = json.loads(row['payload_json'])
                if c.execute('SELECT 1 FROM portal_accounts WHERE username=?', (payload_data['username'],)).fetchone():
                    raise ValueError('این نام کاربری در این فاصله ثبت شده است؛ ثبت‌نام را دوباره انجام دهید.')
                if c.execute('SELECT 1 FROM customers WHERE phone=?', (phone,)).fetchone():
                    raise ValueError('برای این شماره قبلاً حساب ساخته شده است؛ از ورود استفاده کنید.')
                cust_code = 'WEB-' + datetime.now().strftime('%y%m%d%H%M%S%f')
                c.execute('INSERT INTO customers(code,name,phone,email,city,address,credit_limit,created_at) VALUES(?,?,?,?,?,?,0,?)',
                    (cust_code,payload_data['name'],phone,payload_data['email'],payload_data['city'],payload_data['address'],date.today().isoformat()))
                cid = c.execute('SELECT last_insert_rowid()').fetchone()[0]
                c.execute('INSERT INTO portal_accounts(customer_id,username,password_hash,created_at) VALUES(?,?,?,?)',
                    (cid,payload_data['username'],payload_data['password_hash'],datetime.now().isoformat()))
                c.execute('DELETE FROM portal_registration_otps WHERE phone=?', (phone,))
                c.commit()
                old_sid = getattr(self, 'sid', None)
                new_sid = secrets.token_urlsafe(32)
                new_sess = {'csrf': secrets.token_urlsafe(24), 'cid': cid}
                if s.get('pending_cart'): new_sess['pending_cart'] = s['pending_cart']
                if s.get('pending_notes'): new_sess['pending_notes'] = s['pending_notes']
                SESS.pop(old_sid, None)
                SESS[new_sid] = new_sess
                self.sid = new_sid; self.s = new_sess; self.new = new_sid
                self.redir('/products?restore=1' if new_sess.get('pending_cart') else '/')
            except ValueError as exc:
                c.rollback()
                otp_registration_page(self, str(exc))
            except sqlite3.IntegrityError:
                c.rollback()
                otp_registration_page(self, 'نام کاربری یا شماره موبایل تکراری است؛ ثبت‌نام را دوباره انجام دهید.')
            finally:
                c.close()
            return
        if path == '/resend-otp':
            phone = s.get('pending_phone')
            if not phone:
                self.redir('/register'); return
            c = db()
            try:
                row = c.execute('SELECT * FROM portal_registration_otps WHERE phone=?', (phone,)).fetchone()
                if not row:
                    raise ValueError('درخواست تأیید پیدا نشد؛ ثبت‌نام را دوباره آغاز کنید.')
                now = time.time()
                if now - float(row['last_sent_at']) < 60:
                    raise ValueError('برای ارسال دوباره کد، حداقل ۶۰ ثانیه صبر کنید.')
                otp = str(secrets.randbelow(900000) + 100000)
                c.execute('UPDATE portal_registration_otps SET code_hash=?,expires_at=?,attempts=0,last_sent_at=? WHERE phone=?',
                    (hashpw(otp),now+300,now,phone))
                c.commit()
                send_smsir_otp(phone, otp)
                otp_registration_page(self, 'کد تازه ارسال شد.')
            except (ValueError, RuntimeError) as exc:
                otp_registration_page(self, str(exc))
            finally:
                c.close()
            return
        if path == '/login':
            ip = self.client_address[0]
            if auth_blocked(ip, 'customer'):
                self.page('ورود موقتاً محدود شد', '<section class="panel"><div class="notice">تعداد تلاش‌های ورود زیاد است؛ ده دقیقه دیگر دوباره تلاش کنید.</div></section>')
                return
            c = db()
            a = c.execute('SELECT * FROM portal_accounts WHERE username=?', (d.get('username','').strip().lower(),)).fetchone()
            c.close()
            if a and verify(d.get('password',''), a['password_hash']):
                auth_succeeded(ip, 'customer')
                old_sid = getattr(self, 'sid', None)
                new_sid = secrets.token_urlsafe(32)
                new_sess = {'csrf': secrets.token_urlsafe(24), 'cid': a['customer_id']}
                if s.get('pending_cart'): new_sess['pending_cart'] = s['pending_cart']
                if s.get('pending_notes'): new_sess['pending_notes'] = s['pending_notes']
                SESS.pop(old_sid, None)
                SESS[new_sid] = new_sess
                self.sid = new_sid; self.s = new_sess; self.new = new_sid
                self.redir('/products?restore=1' if new_sess.get('pending_cart') else '/')
                return
            auth_failed(ip, 'customer')
            self.page('خطا', '<section class="panel"><div class="notice">نام کاربری یا گذرواژه اشتباه است.</div><a href="/login">تلاش دوباره</a></section>')
            return
        if path == '/admin-login':
            ip = self.client_address[0]
            if auth_blocked(ip, 'portal_admin'):
                self.page('ورود موقتاً محدود شد', '<section class="panel"><div class="notice">تعداد تلاش‌های ورود زیاد است؛ ده دقیقه دیگر دوباره تلاش کنید.</div></section>')
                return
            c = db()
            a = c.execute('SELECT * FROM users WHERE username=?', (d.get('username',''),)).fetchone()
            c.close()
            if a and verify(d.get('password',''), a['password_hash']):
                auth_succeeded(ip, 'portal_admin')
                old_sid = getattr(self, 'sid', None)
                new_sid = secrets.token_urlsafe(32)
                new_sess = {'csrf': secrets.token_urlsafe(24), 'admin': True, 'admin_id': a['id']}
                SESS.pop(old_sid, None)
                SESS[new_sid] = new_sess
                self.sid = new_sid; self.s = new_sess; self.new = new_sid
                s = new_sess
                s['admin_id'] = a['id']
                self.redir('/admin')
                return
            auth_failed(ip, 'portal_admin')
            self.page('خطا', '<section class="panel"><div class="notice">ورود مدیر ناموفق بود.</div><a href="/admin">بازگشت</a></section>')
            return
        if path == '/cart-submit':
            cust = self.customer()
            if not cust:
                pending = {k: v for k, v in d.items() if k.startswith('qty_') and v.strip()}
                if pending:
                    s['pending_cart'] = pending
                    s['pending_notes'] = d.get('notes', '').strip()
                self.redir('/login?next=checkout')
                return
            c = db()
            items = []
            try:
                for key, raw in d.items():
                    if not key.startswith('qty_') or not raw.strip():
                        continue
                    parts = key.split('_')
                    if len(parts) != 3:
                        continue
                    pid, dye_id = int(parts[1]), int(parts[2])
                    qty = round(float(raw), 3)
                    if qty <= 0:
                        continue
                    p = c.execute('SELECT * FROM products WHERE id=? AND is_active=1', (pid,)).fetchone()
                    if not p:
                        raise ValueError('یکی از محصولات دیگر فعال نیست.')
                    if dye_id:
                        dye = c.execute('SELECT * FROM dye_lots WHERE id=? AND product_id=?', (dye_id, pid)).fetchone()
                        if not dye:
                            raise ValueError('رنگ انتخاب‌شده معتبر نیست.')
                        color = dye['color'] or p['color'] or 'رنگ ثبت‌نشده'
                        stock = c.execute('''SELECT COALESCE(SUM(r.length_m),0) FROM rolls r JOIN dye_lots d ON d.id=r.dye_lot_id
                            WHERE r.product_id=? AND r.dye_lot_id=? AND r.status='available' ''', (pid, dye_id)).fetchone()[0]
                    else:
                        color = p['color'] or 'رنگ ثبت‌نشده'
                        stock = c.execute("SELECT COALESCE(SUM(length_m),0) FROM rolls WHERE product_id=? AND dye_lot_id IS NULL AND status='available'", (pid,)).fetchone()[0]
                    if qty > float(stock) + 0.0001:
                        raise ValueError('متراژ درخواستی رنگ ' + color + ' از موجودی فعلی بیشتر است.')
                    items.append((pid, dye_id or None, color, qty, int(p['unit_price']), ''))
                if not items:
                    raise ValueError('برای ثبت سفارش، حداقل متراژ یک پارچه و رنگ را وارد کنید.')
                # Prevent duplicate product/color rows from exceeding stock in aggregate.
                totals = {}
                for it in items:
                    k = (it[0], it[1])
                    totals[k] = totals.get(k, 0) + it[3]
                for (pid, dye_id), qty in totals.items():
                    if dye_id:
                        stock = c.execute("SELECT COALESCE(SUM(length_m),0) FROM rolls WHERE product_id=? AND dye_lot_id=? AND status='available'", (pid, dye_id)).fetchone()[0]
                    else:
                        stock = c.execute("SELECT COALESCE(SUM(length_m),0) FROM rolls WHERE product_id=? AND dye_lot_id IS NULL AND status='available'", (pid,)).fetchone()[0]
                    if qty > float(stock) + 0.0001:
                        raise ValueError('جمع متراژ انتخابی برای سری رنگرزی ' + str(dye_id or 'ثبت‌نشده') + ' بیشتر از موجودی همان سری است.')
                stamp = datetime.now().strftime('%y%m%d%H%M%S%f')
                req = 'WEB-REQ-' + stamp
                c.execute('INSERT INTO portal_web_orders(request_no,customer_id,notes,status,created_at) VALUES(?,?,?,?,?)',
                          (req, cust['id'], d.get('notes','').strip(), 'pending', datetime.now().isoformat(timespec='minutes')))
                wid = c.execute('SELECT last_insert_rowid()').fetchone()[0]
                c.executemany('''INSERT INTO portal_web_order_items(web_order_id,product_id,dye_lot_id,color,quantity_m,unit_price,notes)
                    VALUES(?,?,?,?,?,?,?)''', [(wid, *it) for it in items])
                c.commit()
            except (ValueError, TypeError, sqlite3.Error) as e:
                c.rollback()
                c.close()
                self.page('بررسی سبد سفارش', '<section class="panel"><div class="notice">' + esc(str(e)) + '</div><a class="btn" href="/products">بازگشت به کاتالوگ</a></section>', True)
                return
            c.close()
            s.pop('pending_cart', None)
            s.pop('pending_notes', None)
            self.redir('/my-orders')
            return
        if path == '/web-review' and s.get('admin'):
            try:
                rid = int(d.get('rid', '0'))
            except Exception:
                rid = 0
            c = db()
            try:
                c.execute('BEGIN IMMEDIATE')
                req = c.execute('SELECT * FROM portal_web_orders WHERE id=?', (rid,)).fetchone()
                if not req or req['status'] != 'pending':
                    c.rollback()
                    c.close()
                    self.redir('/admin')
                    return
                if d.get('decision') == 'reject':
                    c.execute("UPDATE portal_web_orders SET status='rejected',reviewed_at=? WHERE id=?",
                              (datetime.now().isoformat(timespec='minutes'), rid))
                    c.commit()
                    c.close()
                    self.redir('/admin')
                    return
                req_items = c.execute('SELECT * FROM portal_web_order_items WHERE web_order_id=? ORDER BY id', (rid,)).fetchall()
                # Re-check each selected color's available stock at approval time.
                for it in req_items:
                    if it['dye_lot_id']:
                        stock = c.execute('''SELECT COALESCE(SUM(r.length_m),0) FROM rolls r JOIN dye_lots d ON d.id=r.dye_lot_id
                            WHERE r.product_id=? AND r.dye_lot_id=? AND r.status='available' ''', (it['product_id'], it['dye_lot_id'])).fetchone()[0]
                    else:
                        stock = c.execute("SELECT COALESCE(SUM(length_m),0) FROM rolls WHERE product_id=? AND dye_lot_id IS NULL AND status='available'", (it['product_id'],)).fetchone()[0]
                    same = sum(float(x['quantity_m']) for x in req_items if x['product_id']==it['product_id'] and x['dye_lot_id']==it['dye_lot_id'])
                    if float(stock) + 0.0001 < same:
                        raise ValueError('موجودی رنگ ' + it['color'] + ' برای تأیید کامل سفارش کافی نیست.')
                stamp = datetime.now().strftime('%y%m%d%H%M%S%f')
                order_no = 'WEB-ORD-' + stamp
                invoice_no = 'WEB-INV-' + stamp
                c.execute('INSERT INTO orders(order_no,customer_id,order_date,status,notes,created_by) VALUES(?,?,?,?,?,?)',
                          (order_no, req['customer_id'], date.today().isoformat(), 'تأییدشده', req['notes'], s.get('admin_id')))
                oid = c.execute('SELECT last_insert_rowid()').fetchone()[0]
                grand_total = 0
                for it in req_items:
                    if it['dye_lot_id']:
                        rolls = c.execute('''SELECT r.id,r.length_m FROM rolls r JOIN dye_lots d ON d.id=r.dye_lot_id
                            WHERE r.product_id=? AND r.dye_lot_id=? AND r.status='available' ORDER BY r.id''', (it['product_id'], it['dye_lot_id'])).fetchall()
                    else:
                        rolls = c.execute("SELECT id,length_m FROM rolls WHERE product_id=? AND dye_lot_id IS NULL AND status='available' ORDER BY id", (it['product_id'],)).fetchall()
                    left = float(it['quantity_m'])
                    for roll in rolls:
                        if left <= 0.0001:
                            break
                        take = min(left, float(roll['length_m']))
                        remain = round(float(roll['length_m']) - take, 3)
                        c.execute('UPDATE rolls SET length_m=?,status=? WHERE id=?', (remain, 'sold' if remain <= 0.0001 else 'available', roll['id']))
                        line_total = int(round(take * int(it['unit_price'])))
                        c.execute('INSERT INTO order_items(order_id,product_id,roll_id,quantity_m,unit_price,discount,total) VALUES(?,?,?,?,?,?,?)',
                                  (oid, it['product_id'], roll['id'], take, it['unit_price'], 0, line_total))
                        grand_total += line_total
                        left = round(left - take, 3)
                    if left > 0.0001:
                        raise ValueError('موجودی هنگام تخصیص تغییر کرد؛ سفارش تأیید نشد.')
                c.execute('INSERT INTO invoices(invoice_no,order_id,issued_at,status,total,currency) VALUES(?,?,?,?,?,?)',
                          (invoice_no, oid, datetime.now().isoformat(timespec='minutes'), 'issued', grand_total, 'TOMAN'))
                c.execute("UPDATE portal_web_orders SET status='approved',reviewed_at=?,order_id=? WHERE id=?",
                          (datetime.now().isoformat(timespec='minutes'), oid, rid))
                c.commit()
            except (ValueError, sqlite3.Error) as e:
                c.rollback()
                c.close()
                self.page('تأیید انجام نشد', '<section class="panel"><div class="notice">' + esc(str(e)) + '</div><a class="btn" href="/admin">بازگشت به مدیریت</a></section>')
                return
            c.close()
            self.redir('/admin')
            return
        # Compatibility with requests created by the previous single-product portal.
        if path == '/order':
            cust = self.customer()
            if not cust:
                self.redir('/login')
                return
            try:
                pid, qty = int(d.get('pid', '0')), float(d.get('qty', '0'))
            except Exception:
                pid, qty = 0, 0
            c = db()
            p = c.execute('SELECT * FROM products WHERE id=? AND is_active=1', (pid,)).fetchone()
            stock = c.execute("SELECT COALESCE(SUM(length_m),0) FROM rolls WHERE product_id=? AND status='available'", (pid,)).fetchone()[0] if p else 0
            if not p or qty <= 0 or qty > stock:
                c.close()
                self.page('خطا', '<section class="panel"><div class="notice">موجودی یا متراژ واردشده معتبر نیست.</div></section>', True)
                return
            req = 'PR-' + datetime.now().strftime('%y%m%d%H%M%S%f')
            c.execute('INSERT INTO portal_requests(request_no,customer_id,product_id,quantity_m,unit_price,notes,status,created_at) VALUES(?,?,?,?,?,?,?,?)',
                      (req, cust['id'], pid, qty, p['unit_price'], d.get('notes',''), 'pending', datetime.now().isoformat(timespec='minutes')))
            c.commit(); c.close(); self.redir('/my-orders'); return
        if path == '/review' and s.get('admin'):
            try:
                rid = int(d.get('rid', '0'))
            except Exception:
                rid = 0
            c = db()
            r = c.execute('SELECT * FROM portal_requests WHERE id=?', (rid,)).fetchone()
            if not r or r['status'] != 'pending':
                c.close(); self.redir('/admin'); return
            if d.get('decision') == 'reject':
                c.execute("UPDATE portal_requests SET status='rejected',reviewed_at=? WHERE id=?", (datetime.now().isoformat(timespec='minutes'), rid))
                c.commit(); c.close(); self.redir('/admin'); return
            rolls = c.execute("SELECT id,length_m FROM rolls WHERE product_id=? AND status='available' ORDER BY id", (r['product_id'],)).fetchall()
            if sum(float(x['length_m']) for x in rolls) < float(r['quantity_m']):
                c.close(); self.page('موجودی ناکافی', '<section class="panel"><div class="notice">موجودی فعلی کافی نیست؛ درخواست تأیید نشد.</div></section>'); return
            left = float(r['quantity_m'])
            for roll in rolls:
                if left <= 0: break
                take = min(left, float(roll['length_m']))
                remain = round(float(roll['length_m']) - take, 3)
                c.execute('UPDATE rolls SET length_m=?,status=? WHERE id=?', (remain, 'sold' if remain <= 0.0001 else 'available', roll['id']))
                left = round(left - take, 3)
            stamp = datetime.now().strftime('%y%m%d%H%M%S%f')
            order = 'WEB-ORD-' + stamp; inv = 'WEB-INV-' + stamp
            c.execute('INSERT INTO orders(order_no,customer_id,order_date,status,notes,created_by) VALUES(?,?,?,?,?,?)',
                      (order, r['customer_id'], date.today().isoformat(), 'تأییدشده', r['notes'], s.get('admin_id')))
            oid = c.execute('SELECT last_insert_rowid()').fetchone()[0]
            total = int(round(float(r['quantity_m']) * int(r['unit_price'])))
            c.execute('INSERT INTO order_items(order_id,product_id,roll_id,quantity_m,unit_price,discount,total) VALUES(?,?,?,?,?,?,?)',
                      (oid, r['product_id'], None, r['quantity_m'], r['unit_price'], 0, total))
            c.execute('INSERT INTO invoices(invoice_no,order_id,issued_at,status,total,currency) VALUES(?,?,?,?,?,?)',
                      (inv, oid, datetime.now().isoformat(timespec='minutes'), 'issued', total, 'TOMAN'))
            c.execute("UPDATE portal_requests SET status='approved',reviewed_at=?,order_id=? WHERE id=?",
                      (datetime.now().isoformat(timespec='minutes'), oid, rid))
            c.commit(); c.close(); self.redir('/admin'); return
        self.redir('/')


if __name__ == '__main__':
    init()
    print('MATIN TEXTILE customer portal: http://127.0.0.1:5001')
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
