# -*- coding: utf-8 -*-
"""MATIN TEXTILE | قماش متین - integrated gateway prototype 0.5.
Uses only Python standard library. Intended for local testing, not public production.
"""
from __future__ import annotations
import os, re, hmac, hashlib, secrets, sqlite3, html, json
from pathlib import Path
from datetime import datetime, date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import urlparse, parse_qs
from sana_foundation import (init_foundation, get_configuration, update_configuration, CONFIG_DEFINITIONS, CATEGORY_LABELS)
from sana_storage import connect_database, initialize_metadata

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = Path(os.environ.get("MATIN_DB_PATH", str(DATA_DIR / "matin_textile.sqlite3")))
PORT = int(os.environ.get("MATIN_PORT", "5000"))
ADMIN_USER = os.environ.get("MATIN_ADMIN_USER", "").strip()
ADMIN_PASSWORD = os.environ.get("MATIN_ADMIN_PASSWORD", "")
SESSIONS: dict[str, dict] = {}

TRANSLATIONS = {
    "fa": {
        "dashboard":"داشبورد مدیریتی", "customers":"مشتریان", "suppliers":"تأمین‌کنندگان", "factories":"کارخانه‌ها و پیمانکاران",
        "products":"محصولات و کارت رنگ", "rolls":"انبار و رول‌ها", "orders":"فروش و فاکتورها", "payments":"دریافت‌ها و چک‌ها",
        "checks":"مدیریت چک‌ها", "reports":"گزارش‌های مدیریتی", "settings":"تنظیمات", "logout":"خروج",
        "welcome":"خوش آمدید", "overview":"نمای کلی عملیات فروشگاه", "demo_notice":"نسخه آزمایشی یکپارچه — اطلاعات اولیه پایگاه داده نمونه و ساختگی است.",
        "customers_count":"تعداد مشتریان", "suppliers_count":"تأمین‌کنندگان", "products_count":"محصولات فعال", "available_rolls":"رول‌های آماده فروش",
        "open_receivables":"مانده مطالبات", "sales_total":"جمع فاکتورها", "recent_orders":"آخرین سفارش‌ها", "quick_actions":"دسترسی سریع",
        "new_customer":"ثبت مشتری", "new_product":"ثبت محصول", "new_roll":"ثبت رول", "new_order":"ثبت فروش / سفارش",
        "name":"نام و نام خانوادگی / نام شرکت", "phone":"شماره تماس", "email":"ایمیل", "city":"شهر", "credit_limit":"سقف اعتبار (تومان)",
        "code":"کد", "category":"دسته‌بندی", "fiber":"ترکیب الیاف", "width":"عرض (سانتی‌متر)", "color":"رنگ", "unit_price":"قیمت هر متر (تومان)",
        "product":"محصول", "dye_lot":"بچ رنگرزی", "roll_code":"شناسه رول", "meters":"متراژ (متر)", "warehouse":"محل انبار", "status":"وضعیت",
        "customer":"مشتری", "roll_optional":"رول (اختیاری؛ انتخاب رول، کل رول را رزرو می‌کند)", "quantity":"متراژ درخواستی (متر)",
        "discount":"تخفیف (تومان)", "notes":"توضیحات", "create":"ثبت اطلاعات", "save":"ذخیره تغییرات", "cancel":"انصراف", "actions":"عملیات",
        "invoice":"فاکتور", "invoice_no":"شماره فاکتور", "date":"تاریخ", "total":"مبلغ کل", "paid":"پرداخت‌شده", "balance":"مانده", "method":"روش دریافت",
        "amount":"مبلغ (تومان)", "reference":"شناسه پیگیری", "check_no":"شماره چک", "bank":"بانک", "due_date":"تاریخ سررسید", "add_payment":"ثبت دریافت",
        "cash":"نقدی", "card":"کارت‌خوان", "transfer":"حواله بانکی", "cheque":"چک", "pending":"در انتظار وصول", "cleared":"وصول‌شده", "bounced":"برگشتی",
        "clear_check":"ثبت وصول", "bounce_check":"ثبت برگشت", "print":"چاپ فاکتور", "back":"بازگشت", "login":"ورود به سامانه", "username":"نام کاربری", "password":"گذرواژه",
        "login_hint":"نام کاربری و گذرواژه مدیر را وارد کنید.", "change_password":"تغییر گذرواژه مدیر", "current_password":"گذرواژه فعلی", "new_password":"گذرواژه جدید",
        "confirm_password":"تکرار گذرواژه جدید", "save_password":"تغییر گذرواژه", "language":"زبان", "fa":"فارسی", "en":"English",
        "factory":"کارخانه", "supplier":"تأمین‌کننده", "address":"نشانی", "contact":"مسئول تماس", "fabric":"پارچه", "active":"فعال", "reserved":"رزروشده", "sold":"فروخته‌شده",
        "available":"آماده فروش", "issued":"صادرشده", "paid_status":"تسویه‌شده", "order_no":"شماره سفارش", "allocation":"تخصیص رول", "credit_warning":"هشدار سقف اعتبار",
        "override_credit":"با تأیید مدیر، از سقف اعتبار عبور می‌کنم", "login_error":"نام کاربری یا گذرواژه نادرست است.", "csrf_error":"درخواست معتبر نیست؛ صفحه را تازه‌سازی کنید.",
        "saved":"اطلاعات با موفقیت ثبت شد.", "error":"خطا", "no_data":"اطلاعاتی برای نمایش وجود ندارد.", "cash_only":"سقف اعتبار صفر است؛ برای ثبت فروش نسیه تأیید مدیر لازم است.",
        "sample":"نمونه", "invoice_note":"این سند نمونه آزمایشی است و به‌تنهایی فاکتور رسمی مالیاتی محسوب نمی‌شود.", "customer_portal":"درگاه مستقل مشتریان فعال است؛ ثبت و پیگیری سفارش از پورتال انجام می‌شود.",
        "product_code":"کد محصول", "dye_code":"کد بچ", "roll_status":"وضعیت رول", "stock_value":"ارزش تقریبی موجودی", "open_checks":"چک‌های در انتظار وصول",
        "report_summary":"خلاصه وضعیت مالی و موجودی", "change_saved":"گذرواژه با موفقیت تغییر کرد.", "wrong_current":"گذرواژه فعلی صحیح نیست.", "password_mismatch":"گذرواژه جدید و تکرار آن یکسان نیست.",
        "min_password":"گذرواژه جدید باید حداقل ۱۰ نویسه باشد.", "invoice_created":"فروش و فاکتور آزمایشی ثبت شد.", "payment_saved":"دریافت ثبت شد.", "check_updated":"وضعیت چک به‌روزرسانی شد.",
        "credit_exceeded":"سقف اعتبار مشتری کافی نیست. برای ادامه، گزینه تأیید مدیر را فعال کنید.", "invalid_roll":"رول انتخاب‌شده آماده فروش نیست یا با محصول انتخابی تطابق ندارد.",
        "invalid_amount":"مبلغ یا متراژ واردشده معتبر نیست.", "footer":"MATIN TEXTILE — نسخه آزمایشی یکپارچه ۰٫۵٫۰", "no_public":"این نسخه یک نمونه یکپارچه‌سازی است؛ پیش از استفاده واقعی باید امنیت، نشست پایدار و پایگاه داده پایدار تکمیل شود."
    },
    "en": {
        "dashboard":"Management dashboard", "customers":"Customers", "suppliers":"Suppliers", "factories":"Factories & contractors",
        "products":"Products & color cards", "rolls":"Inventory & rolls", "orders":"Sales & invoices", "payments":"Receipts & checks",
        "checks":"Check management", "reports":"Management reports", "settings":"Settings", "logout":"Sign out",
        "welcome":"Welcome", "overview":"Store operations overview", "demo_notice":"Local demo version — all records in this database are fictional sample data.",
        "customers_count":"Customers", "suppliers_count":"Suppliers", "products_count":"Active products", "available_rolls":"Available rolls",
        "open_receivables":"Outstanding receivables", "sales_total":"Invoice total", "recent_orders":"Recent orders", "quick_actions":"Quick actions",
        "new_customer":"Add customer", "new_product":"Add product", "new_roll":"Add roll", "new_order":"New sale / order",
        "name":"Name / company", "phone":"Phone", "email":"Email", "city":"City", "credit_limit":"Credit limit (Toman)",
        "code":"Code", "category":"Category", "fiber":"Fiber composition", "width":"Width (cm)", "color":"Color", "unit_price":"Price per meter (Toman)",
        "product":"Product", "dye_lot":"Dye lot", "roll_code":"Roll ID", "meters":"Length (m)", "warehouse":"Warehouse", "status":"Status",
        "customer":"Customer", "roll_optional":"Roll (optional; selecting a roll reserves the whole roll)", "quantity":"Requested length (m)",
        "discount":"Discount (Toman)", "notes":"Notes", "create":"Save record", "save":"Save changes", "cancel":"Cancel", "actions":"Actions",
        "invoice":"Invoice", "invoice_no":"Invoice number", "date":"Date", "total":"Total", "paid":"Paid", "balance":"Balance", "method":"Payment method",
        "amount":"Amount (Toman)", "reference":"Reference", "check_no":"Check number", "bank":"Bank", "due_date":"Due date", "add_payment":"Record receipt",
        "cash":"Cash", "card":"Card terminal", "transfer":"Bank transfer", "cheque":"Cheque", "pending":"Awaiting clearance", "cleared":"Cleared", "bounced":"Bounced",
        "clear_check":"Mark cleared", "bounce_check":"Mark bounced", "print":"Print invoice", "back":"Back", "login":"Sign in", "username":"Username", "password":"Password",
        "login_hint":"Enter the administrator username and password.", "change_password":"Change administrator password", "current_password":"Current password", "new_password":"New password",
        "confirm_password":"Confirm new password", "save_password":"Change password", "language":"Language", "fa":"فارسی", "en":"English",
        "factory":"Factory", "supplier":"Supplier", "address":"Address", "contact":"Contact person", "fabric":"Fabric", "active":"Active", "reserved":"Reserved", "sold":"Sold",
        "available":"Available", "issued":"Issued", "paid_status":"Paid", "order_no":"Order number", "allocation":"Roll allocation", "credit_warning":"Credit limit warning",
        "override_credit":"I approve exceeding the credit limit", "login_error":"Incorrect username or password.", "csrf_error":"Invalid request; please refresh the page.",
        "saved":"Record saved successfully.", "error":"Error", "no_data":"No records to display.", "cash_only":"Credit limit is zero; manager approval is required for an unpaid sale.",
        "sample":"Sample", "invoice_note":"This is a sample document and is not, by itself, a tax-compliant official invoice.", "customer_portal":"The independent customer portal is active for product selection and order tracking.",
        "product_code":"Product code", "dye_code":"Dye lot code", "roll_status":"Roll status", "stock_value":"Estimated inventory value", "open_checks":"Checks awaiting clearance",
        "report_summary":"Financial and inventory summary", "change_saved":"Password changed successfully.", "wrong_current":"Current password is incorrect.", "password_mismatch":"New password and confirmation do not match.",
        "min_password":"New password must contain at least 10 characters.", "invoice_created":"Demo sale and invoice created.", "payment_saved":"Receipt recorded.", "check_updated":"Check status updated.",
        "credit_exceeded":"Customer credit limit is insufficient. Enable manager approval to continue.", "invalid_roll":"Selected roll is unavailable or does not match the selected product.",
        "invalid_amount":"Entered amount or length is invalid.", "footer":"MATIN TEXTILE — Local demo 0.4.0", "no_public":"This version is for local testing; security, hosting and payment must be completed before public release."
    }
}

NAV = [("/", "dashboard", "⌂"), ("/customers", "customers", "♙"), ("/suppliers", "suppliers", "⇄"),
       ("/factories", "factories", "▦"), ("/products", "products", "▧"), ("/rolls", "rolls", "▤"),
       ("/orders", "orders", "▣"), ("/payments", "payments", "＄"), ("/checks", "checks", "◷"),
       ("/reports", "reports", "▥"), ("/settings", "settings", "⚙")]

def tr(lang, key): return TRANSLATIONS.get(lang, TRANSLATIONS["fa"]).get(key, key)
def esc(value): return html.escape("" if value is None else str(value), quote=True)
def fa_digits(value): return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
def money(value, lang="fa"):
    s = f"{int(value or 0):,}"
    return fa_digits(s) if lang == "fa" else s

def connect():
    return connect_database(DB_PATH, timeout=20)

def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 240_000)
    return salt.hex() + "$" + digest.hex()

def verify_password(password, stored):
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        test = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 240_000).hex()
        return hmac.compare_digest(test, digest_hex)
    except Exception:
        return False

def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = connect()
    initialize_metadata(conn)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, full_name TEXT NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'admin', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT NOT NULL, phone TEXT, email TEXT, city TEXT, address TEXT, credit_limit INTEGER NOT NULL DEFAULT 0, is_active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS suppliers(id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT NOT NULL, country TEXT, phone TEXT, email TEXT, city TEXT, notes TEXT);
    CREATE TABLE IF NOT EXISTS factories(id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT NOT NULL, city TEXT, specialty TEXT, contact TEXT, phone TEXT);
    CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, category TEXT, fiber TEXT, width_cm REAL, color TEXT, unit TEXT DEFAULT 'متر', unit_price INTEGER NOT NULL DEFAULT 0, is_active INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS dye_lots(id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, product_id INTEGER NOT NULL REFERENCES products(id), factory_id INTEGER REFERENCES factories(id), color TEXT, batch_date TEXT, qc_status TEXT DEFAULT 'تأییدشده', notes TEXT);
    CREATE TABLE IF NOT EXISTS rolls(id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, product_id INTEGER NOT NULL REFERENCES products(id), dye_lot_id INTEGER REFERENCES dye_lots(id), length_m REAL NOT NULL, warehouse TEXT, status TEXT NOT NULL DEFAULT 'available', notes TEXT);
    CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, order_no TEXT UNIQUE NOT NULL, customer_id INTEGER NOT NULL REFERENCES customers(id), order_date TEXT NOT NULL, status TEXT NOT NULL, notes TEXT, created_by INTEGER REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS order_items(id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE, product_id INTEGER NOT NULL REFERENCES products(id), roll_id INTEGER REFERENCES rolls(id), quantity_m REAL NOT NULL, unit_price INTEGER NOT NULL, discount INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS invoices(id INTEGER PRIMARY KEY, invoice_no TEXT UNIQUE NOT NULL, order_id INTEGER UNIQUE NOT NULL REFERENCES orders(id), issued_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'issued', total INTEGER NOT NULL, currency TEXT NOT NULL DEFAULT 'TOMAN');
    CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES invoices(id), paid_at TEXT NOT NULL, amount INTEGER NOT NULL, method TEXT NOT NULL, status TEXT NOT NULL, reference TEXT, notes TEXT);
    CREATE TABLE IF NOT EXISTS checks(id INTEGER PRIMARY KEY, payment_id INTEGER UNIQUE NOT NULL REFERENCES payments(id), check_no TEXT NOT NULL, bank TEXT, due_date TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending');
    CREATE TABLE IF NOT EXISTS audit_logs(id INTEGER PRIMARY KEY, user_id INTEGER, event TEXT NOT NULL, details TEXT, created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_roll_status ON rolls(status);
    CREATE INDEX IF NOT EXISTS idx_invoice_order ON invoices(order_id);
    CREATE INDEX IF NOT EXISTS idx_payment_invoice ON payments(invoice_id);
    """)
    init_foundation(conn)
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        if not ADMIN_USER or len(ADMIN_PASSWORD) < 12:
            conn.close()
            raise RuntimeError("برای ایجاد مدیر اولیه، MATIN_ADMIN_USER و MATIN_ADMIN_PASSWORD (حداقل ۱۲ نویسه) را تنظیم کنید.")
        conn.execute("INSERT INTO users(username,full_name,password_hash,role,created_at) VALUES(?,?,?,?,?)",
                     (ADMIN_USER, "مدیر اصلی قماش متین", hash_password(ADMIN_PASSWORD), "admin", datetime.now().isoformat(timespec="seconds")))
    if conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0:
        seed(conn)
    conn.commit(); conn.close()

def seed(conn):
    now = date.today().isoformat()
    factories = [
        ("F-001", "کارخانه نمونه آذرنخ", "تبریز", "بافت و تکمیل پارچه", "مدیر فروش", "041-00000001"),
        ("F-002", "کارخانه نمونه کویرتکس", "یزد", "رنگرزی و تکمیل", "کارشناس تولید", "035-00000002"),
        ("F-003", "کارخانه نمونه سپهرپارچه", "اصفهان", "بافت پارچه‌های ترکیبی", "واحد بازرگانی", "031-00000003")]
    conn.executemany("INSERT INTO factories(code,name,city,specialty,contact,phone) VALUES(?,?,?,?,?,?)", factories)
    suppliers = [
        ("SUP-001","بازرگانی نخ آریا","ایران","021-00000011","sales@example.invalid","تهران","تأمین نخ نمونه"),
        ("SUP-002","تجارت رنگین‌دانه","ایران","021-00000012","info@example.invalid","تهران","مواد رنگرزی نمونه"),
        ("SUP-003","East Loom Trading","چین","+86-00000013","china@example.invalid","شانگهای","تأمین‌کننده خارجی نمونه"),
        ("SUP-004","Anatolia Textile Supply","ترکیه","+90-00000014","tr@example.invalid","استانبول","تأمین‌کننده خارجی نمونه")]
    conn.executemany("INSERT INTO suppliers(code,name,country,phone,email,city,notes) VALUES(?,?,?,?,?,?,?)", suppliers)
    customers = [
        ("C-001","فروشگاه پارچه نگین","09120000001","negin@example.invalid","تهران","نشانی نمونه تهران",180_000_000),
        ("C-002","پوشاک آوید","09120000002","avid@example.invalid","تبریز","نشانی نمونه تبریز",90_000_000),
        ("C-003","تولیدی مهتاب","09120000003","mahtab@example.invalid","اصفهان","نشانی نمونه اصفهان",120_000_000),
        ("C-004","بازرگانی سپیدار","09120000004","sepidar@example.invalid","مشهد","نشانی نمونه مشهد",60_000_000),
        ("C-005","مشتری نقدی نمونه","09120000005","cash@example.invalid","شیراز","نشانی نمونه شیراز",0)]
    conn.executemany("INSERT INTO customers(code,name,phone,email,city,address,credit_limit,created_at) VALUES(?,?,?,?,?,?,?,?)",
                      [(*x, now) for x in customers])
    products = [
        ("FAB-001","پارچه کرپ ساده","پارچه پوشاک","پلی‌استر / ویسکوز",150,"مشکی",620_000),
        ("FAB-002","پارچه کتان کش","پارچه پوشاک","پنبه / الاستین",145,"سرمه‌ای",480_000),
        ("FAB-003","پارچه مبلی شانل","پارچه مبلی","پلی‌استر",140,"طوسی روشن",890_000),
        ("FAB-004","پارچه فاستونی","پارچه رسمی","پشم / پلی‌استر",150,"ذغالی",1_150_000),
        ("FAB-005","پارچه تریکو پنبه‌ای","پارچه کشباف","پنبه",180,"سفید",390_000)]
    conn.executemany("INSERT INTO products(code,name,category,fiber,width_cm,color,unit_price) VALUES(?,?,?,?,?,?,?)", products)
    product_ids = {r["code"]:r["id"] for r in conn.execute("SELECT id,code FROM products")}
    factory_ids = {r["code"]:r["id"] for r in conn.execute("SELECT id,code FROM factories")}
    lots = [
        ("LOT-1405-001",product_ids["FAB-001"],factory_ids["F-001"],"مشکی",now,"تأییدشده","بچ نمونه یکسان"),
        ("LOT-1405-002",product_ids["FAB-002"],factory_ids["F-002"],"سرمه‌ای",now,"تأییدشده","بچ نمونه"),
        ("LOT-1405-003",product_ids["FAB-003"],factory_ids["F-003"],"طوسی روشن",now,"در انتظار کنترل","نمونه نیازمند QC"),
        ("LOT-1405-004",product_ids["FAB-004"],factory_ids["F-001"],"ذغالی",now,"تأییدشده","بچ نمونه")]
    conn.executemany("INSERT INTO dye_lots(code,product_id,factory_id,color,batch_date,qc_status,notes) VALUES(?,?,?,?,?,?,?)", lots)
    lot_ids = {r["code"]:r["id"] for r in conn.execute("SELECT id,code FROM dye_lots")}
    rolls = [
        ("R-1001",product_ids["FAB-001"],lot_ids["LOT-1405-001"],72,"انبار مرکزی","available"),
        ("R-1002",product_ids["FAB-001"],lot_ids["LOT-1405-001"],68,"انبار مرکزی","available"),
        ("R-1003",product_ids["FAB-001"],lot_ids["LOT-1405-001"],75,"انبار مرکزی","available"),
        ("R-2001",product_ids["FAB-002"],lot_ids["LOT-1405-002"],90,"انبار مرکزی","available"),
        ("R-2002",product_ids["FAB-002"],lot_ids["LOT-1405-002"],84,"انبار مرکزی","available"),
        ("R-3001",product_ids["FAB-003"],lot_ids["LOT-1405-003"],45,"انبار شماره ۲","available"),
        ("R-3002",product_ids["FAB-003"],lot_ids["LOT-1405-003"],52,"انبار شماره ۲","available"),
        ("R-4001",product_ids["FAB-004"],lot_ids["LOT-1405-004"],60,"انبار مرکزی","available"),
        ("R-5001",product_ids["FAB-005"],None,100,"انبار مرکزی","available"),
        ("R-5002",product_ids["FAB-005"],None,95,"انبار مرکزی","available")]
    conn.executemany("INSERT INTO rolls(code,product_id,dye_lot_id,length_m,warehouse,status) VALUES(?,?,?,?,?,?)", rolls)
    # Three realistic sample invoices: one partially paid, one cheque pending, one fully paid.
    cust_ids = {r["code"]:r["id"] for r in conn.execute("SELECT id,code FROM customers")}
    roll_ids = {r["code"]:r["id"] for r in conn.execute("SELECT id,code FROM rolls")}
    product_rows = {r["code"]:r for r in conn.execute("SELECT * FROM products")}
    samples = [
        ("MT-1405-0001","ORD-1405-0001","C-001","FAB-001","R-1001",72,620_000,0),
        ("MT-1405-0002","ORD-1405-0002","C-002","FAB-002","R-2001",90,480_000,1),
        ("MT-1405-0003","ORD-1405-0003","C-003","FAB-005",None,40,390_000,2)]
    for inv_no, order_no, ccode, pcode, rcode, qty, price, idx in samples:
        conn.execute("INSERT INTO orders(order_no,customer_id,order_date,status,notes,created_by) VALUES(?,?,?,?,?,1)",
                     (order_no,cust_ids[ccode],now,"ثبت‌شده","سفارش آزمایشی — اطلاعات ساختگی"))
        oid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        total = qty * price
        conn.execute("INSERT INTO order_items(order_id,product_id,roll_id,quantity_m,unit_price,discount,total) VALUES(?,?,?,?,?,?,?)",
                     (oid,product_ids[pcode],roll_ids.get(rcode) if rcode else None,qty,price,0,total))
        conn.execute("INSERT INTO invoices(invoice_no,order_id,issued_at,status,total,currency) VALUES(?,?,?,?,?,?)",
                     (inv_no,oid,datetime.now().isoformat(timespec="minutes"),"issued",total,"TOMAN"))
        iid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        if rcode:
            conn.execute("UPDATE rolls SET status='reserved' WHERE id=?",(roll_ids[rcode],))
        if idx == 0:
            conn.execute("INSERT INTO payments(invoice_id,paid_at,amount,method,status,reference) VALUES(?,?,?,?,?,?)",
                         (iid,datetime.now().isoformat(timespec="minutes"),20_000_000,"transfer","cleared","DEMO-TR-001"))
        elif idx == 1:
            conn.execute("INSERT INTO payments(invoice_id,paid_at,amount,method,status,reference) VALUES(?,?,?,?,?,?)",
                         (iid,datetime.now().isoformat(timespec="minutes"),10_000_000,"cheque","pending","DEMO-CH-002"))
            pid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute("INSERT INTO checks(payment_id,check_no,bank,due_date,status) VALUES(?,?,?,?,?)",
                         (pid,"123456-DEMO","بانک نمونه",date.today().isoformat(),"pending"))
        else:
            conn.execute("INSERT INTO payments(invoice_id,paid_at,amount,method,status,reference) VALUES(?,?,?,?,?,?)",
                         (iid,datetime.now().isoformat(timespec="minutes"),total,"cash","cleared","DEMO-CASH-003"))

def query_all(sql, args=()):
    conn=connect(); rows=conn.execute(sql,args).fetchall(); conn.close(); return rows
def query_one(sql, args=()):
    conn=connect(); row=conn.execute(sql,args).fetchone(); conn.close(); return row
def log_event(user_id, event, details=""):
    conn=connect(); conn.execute("INSERT INTO audit_logs(user_id,event,details,created_at) VALUES(?,?,?,?)",
                                 (user_id,event,details,datetime.now().isoformat(timespec="seconds"))); conn.commit(); conn.close()
def invoice_balance(invoice_id):
    row=query_one("SELECT i.total-COALESCE(SUM(CASE WHEN p.status='cleared' THEN p.amount ELSE 0 END),0) AS balance FROM invoices i LEFT JOIN payments p ON p.invoice_id=i.id WHERE i.id=? GROUP BY i.id",(invoice_id,))
    return int(row["balance"] if row else 0)
def customer_outstanding(customer_id):
    row=query_one("SELECT COALESCE(SUM(i.total),0)-COALESCE(SUM(CASE WHEN p.status='cleared' THEN p.amount ELSE 0 END),0) AS balance FROM invoices i JOIN orders o ON o.id=i.order_id LEFT JOIN payments p ON p.invoice_id=i.id WHERE o.customer_id=?",(customer_id,))
    return int(row["balance"] if row else 0)

CSS = r"""
:root{--navy:#14263d;--navy2:#1d3854;--teal:#168c87;--teal2:#dff3ef;--gold:#c49a50;--ink:#1d2939;--muted:#667085;--bg:#f3f5f8;--line:#e5e9ef;--white:#fff;--red:#b42318;--green:#067647;--shadow:0 8px 28px rgba(20,38,61,.07)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font-family:Tahoma,"Segoe UI",Arial,sans-serif;font-size:14px;line-height:1.7}a{color:inherit;text-decoration:none}button,input,select,textarea{font:inherit}.shell{display:flex;min-height:100vh}.sidebar{width:258px;background:linear-gradient(180deg,var(--navy),#0f1d30);color:#fff;padding:22px 16px;display:flex;flex-direction:column;flex-shrink:0}.brand{padding:8px 12px 24px;border-bottom:1px solid rgba(255,255,255,.12);margin-bottom:18px}.brand-en{font-size:19px;font-weight:800;letter-spacing:1.1px;color:#fff}.brand-fa{font-size:17px;color:#e4c27d;margin-top:3px}.brand-sub{font-size:11px;color:#b8c5d3;margin-top:7px}.nav{display:grid;gap:5px}.nav a{padding:10px 12px;border-radius:10px;color:#d4deea;display:flex;gap:11px;align-items:center;transition:.18s}.nav a:hover,.nav a.active{background:rgba(255,255,255,.12);color:#fff}.nav .ico{width:23px;text-align:center;color:#e4c27d;font-size:17px}.side-bottom{margin-top:auto;padding:16px 10px 0;color:#aab8c8;font-size:11px;border-top:1px solid rgba(255,255,255,.12)}.main{min-width:0;flex:1}.topbar{height:76px;background:#fff;border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;padding:0 30px;gap:16px}.top-title{font-size:19px;font-weight:800}.top-right{display:flex;align-items:center;gap:10px}.user-pill,.lang-pill{border:1px solid var(--line);border-radius:999px;padding:7px 12px;background:#fff;color:#475467;font-size:12px}.lang-pill{color:var(--teal);font-weight:700}.content{padding:26px 30px 42px;max-width:1600px;margin:auto}.eyebrow{color:var(--teal);font-size:12px;font-weight:800;letter-spacing:.4px}.page-title{font-size:24px;font-weight:800;margin:2px 0 4px}.subtle{color:var(--muted)}.notice{background:#fff8e8;border:1px solid #f1dfb7;color:#775719;padding:11px 14px;border-radius:12px;margin:16px 0 20px}.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}.metric{background:#fff;border:1px solid var(--line);border-radius:15px;padding:17px 18px;box-shadow:var(--shadow);position:relative;overflow:hidden}.metric:after{content:"";position:absolute;inset-inline-end:0;top:0;width:4px;height:100%;background:var(--teal)}.metric.gold:after{background:var(--gold)}.metric .label{font-size:12px;color:var(--muted)}.metric .value{font-size:23px;font-weight:800;margin-top:7px;color:var(--navy)}.metric .hint{font-size:11px;color:#98a2b3;margin-top:3px}.panel{background:#fff;border:1px solid var(--line);border-radius:15px;padding:18px;margin-top:18px;box-shadow:var(--shadow)}.panel-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px}.panel h2{font-size:16px;margin:0}.btn{display:inline-flex;align-items:center;justify-content:center;gap:7px;border:0;border-radius:9px;padding:9px 14px;background:var(--teal);color:#fff;font-weight:700;cursor:pointer}.btn:hover{filter:brightness(.96)}.btn.gold{background:var(--gold);color:#1e293b}.btn.light{background:#edf3f5;color:#26465c}.btn.red{background:#fff0ee;color:var(--red)}.btn.small{font-size:11px;padding:6px 9px}.btn.ghost{background:transparent;border:1px solid var(--line);color:#475467}.actions{display:flex;gap:8px;flex-wrap:wrap}.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:11px}table{border-collapse:collapse;width:100%;min-width:650px}th,td{padding:11px 12px;border-bottom:1px solid var(--line);text-align:start;white-space:nowrap}th{background:#f8fafc;color:#667085;font-size:11px;font-weight:800}td{font-size:12px}tr:last-child td{border-bottom:0}.pill{display:inline-flex;padding:3px 9px;border-radius:999px;background:#edf3f5;color:#3b596d;font-size:11px}.pill.green{background:#e8f6ef;color:#067647}.pill.gold{background:#fff5df;color:#946200}.pill.red{background:#fff0ee;color:#b42318}.form-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:13px}.field{display:flex;flex-direction:column;gap:5px}.field label{font-size:12px;font-weight:700;color:#475467}.field input,.field select,.field textarea{width:100%;border:1px solid #d7dee7;border-radius:9px;padding:10px 11px;background:#fff;min-height:42px;color:var(--ink)}.field input:focus,.field select:focus,.field textarea:focus{outline:2px solid #b9e4df;border-color:var(--teal)}.field.full{grid-column:1/-1}.form-actions{margin-top:14px;display:flex;gap:9px;align-items:center;flex-wrap:wrap}.checkline{display:flex;align-items:center;gap:8px;color:#8b4c12;font-size:12px;background:#fff8e8;padding:10px;border-radius:9px}.checkline input{width:auto}.empty{padding:25px;text-align:center;color:#98a2b3}.two-col{display:grid;grid-template-columns:1.15fr .85fr;gap:18px}.quick{display:grid;grid-template-columns:repeat(2,1fr);gap:10px}.quick a{background:#f7fafb;border:1px solid var(--line);padding:14px;border-radius:11px;font-weight:700;color:var(--navy)}.quick a:hover{border-color:#8ccbc4;background:#f1fbf9}.login-wrap{min-height:100vh;display:grid;place-items:center;padding:20px;background:radial-gradient(circle at 15% 15%,#e3f3f0,transparent 35%),linear-gradient(135deg,#14263d,#203e58)}.login-card{background:#fff;width:min(440px,100%);border-radius:22px;padding:32px;box-shadow:0 25px 70px rgba(0,0,0,.2)}.login-brand{text-align:center;margin-bottom:20px}.login-brand .brand-en{color:var(--navy);font-size:23px}.login-brand .brand-fa{color:#a77b2e;font-size:20px}.login-card .field{margin:13px 0}.login-card .btn{width:100%;margin-top:12px;min-height:46px}.demo-creds{background:#f5f7fa;padding:12px;border-radius:10px;color:#475467;font-size:12px;margin-top:15px}.flash{padding:11px 14px;border-radius:10px;margin:10px 0;background:#e8f6ef;color:#067647}.flash.error{background:#fff0ee;color:#b42318}.invoice{background:#fff;max-width:920px;margin:0 auto;padding:32px;border:1px solid var(--line);border-radius:14px}.invoice-head{display:flex;justify-content:space-between;gap:20px;border-bottom:2px solid var(--navy);padding-bottom:18px}.invoice-brand{font-size:20px;font-weight:900;color:var(--navy)}.invoice-brand span{display:block;color:#a77b2e;font-size:16px}.invoice-meta{text-align:end;color:#667085;font-size:12px}.invoice-parties{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin:22px 0}.invoice-parties h3{font-size:12px;color:#667085;margin:0 0 7px}.invoice-total{margin-inline-start:auto;width:min(360px,100%);margin-top:18px}.invoice-total div{display:flex;justify-content:space-between;padding:7px 0;border-bottom:1px solid var(--line)}.invoice-note{background:#fff8e8;color:#775719;padding:10px;border-radius:8px;margin-top:20px;font-size:11px}.footer{text-align:center;color:#98a2b3;font-size:11px;margin-top:28px}.mobile-menu{display:none}@media(max-width:1050px){.grid{grid-template-columns:repeat(2,1fr)}.form-grid{grid-template-columns:repeat(2,1fr)}.sidebar{width:225px}.content{padding:22px}}@media(max-width:760px){.shell{display:block}.sidebar{width:100%;padding:12px 14px}.brand{padding:4px 6px 10px;margin-bottom:10px}.brand-en{font-size:16px}.brand-fa{font-size:14px}.brand-sub{display:none}.nav{display:flex;overflow:auto;padding-bottom:5px}.nav a{white-space:nowrap;padding:8px 10px;font-size:11px}.side-bottom{display:none}.topbar{height:auto;padding:13px 16px}.content{padding:16px}.grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}.metric{padding:13px}.metric .value{font-size:18px}.form-grid,.two-col{grid-template-columns:1fr}.top-title{font-size:15px}.user-pill{display:none}.invoice{padding:16px}.invoice-head{flex-direction:column}.invoice-meta{text-align:start}.invoice-parties{grid-template-columns:1fr}}
@media print{body{background:#fff}.sidebar,.topbar,.no-print,.footer{display:none!important}.content{padding:0;max-width:none}.invoice{border:0;box-shadow:none;max-width:none;padding:0}.invoice-note{border:1px solid #ddd}}
"""

class AppHandler(BaseHTTPRequestHandler):
    server_version = "MatinLocal/0.4"
    def log_message(self, fmt, *args):
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))
    def session(self):
        if hasattr(self, "_session"): return self._session
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        sid = cookie.get("matin_session").value if cookie.get("matin_session") else None
        if not sid or sid not in SESSIONS:
            sid = secrets.token_urlsafe(32)
            SESSIONS[sid] = {"csrf":secrets.token_urlsafe(24), "lang":"fa", "flash":[]}
            self._new_cookie = sid
        self._sid = sid; self._session = SESSIONS[sid]
        return self._session
    def current_user(self):
        uid = self.session().get("user_id")
        return query_one("SELECT id,username,full_name,role FROM users WHERE id=?",(uid,)) if uid else None
    def body_data(self):
        if hasattr(self, "_body_cache"): return self._body_cache
        n = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(n).decode("utf-8", "replace") if n else ""
        parsed = parse_qs(raw, keep_blank_values=True)
        self._body_cache = {k:v[-1] for k,v in parsed.items()}
        return self._body_cache
    def send(self, body, status=200, content_type="text/html; charset=utf-8", headers=None):
        data = body.encode("utf-8") if isinstance(body,str) else body
        self.send_response(status); self.send_header("Content-Type",content_type); self.send_header("Content-Length",str(len(data)))
        self.send_header("X-Content-Type-Options","nosniff"); self.send_header("Referrer-Policy","same-origin")
        self.send_header("Cache-Control","no-store")
        if getattr(self,"_new_cookie",None): self.send_header("Set-Cookie",f"matin_session={self._new_cookie}; Path=/; HttpOnly; SameSite=Lax")
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(data)
    def redirect(self, location): self.send("",303,headers={"Location":location})
    def t(self,key): return tr(self.session().get("lang","fa"),key)
    def flash(self,msg,error=False): self.session().setdefault("flash",[]).append((msg,error))
    def page(self,title,content,active="/"):
        s=self.session(); lang=s.get("lang","fa"); direction="rtl" if lang=="fa" else "ltr"
        flashes="".join(f'<div class="flash {"error" if err else ""}">{esc(msg)}</div>' for msg,err in s.pop("flash",[]))
        links="".join(f'<a class="{"active" if href==active else ""}" href="{href}"><span class="ico">{ico}</span><span>{esc(self.t(key))}</span></a>' for href,key,ico in NAV)
        user=self.current_user()
        topuser=f'<span class="user-pill">{esc(user["full_name"] if user else "")}</span>'
        lang_link="<a class='lang-pill' href='/language?lang=en'>English</a>" if lang=="fa" else "<a class='lang-pill' href='/language?lang=fa'>فارسی</a>"
        logout=f'<form method="post" action="/logout" class="no-print"><input type="hidden" name="csrf" value="{s["csrf"]}"><button class="btn ghost small">{esc(self.t("logout"))}</button></form>'
        html_doc=f'''<!doctype html><html lang="{lang}" dir="{direction}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)} | MATIN TEXTILE</title><style>{CSS}</style></head><body><div class="shell"><aside class="sidebar"><div class="brand"><div class="brand-en">MATIN TEXTILE</div><div class="brand-fa">قماش متین</div><div class="brand-sub">{ "Textile & Apparel Management" if lang=="en" else "سامانه مدیریت نساجی، پارچه و پوشاک"}</div></div><nav class="nav">{links}</nav><div class="side-bottom">{esc(self.t("footer"))}<br>Integrated demo service</div></aside><main class="main"><header class="topbar"><div class="top-title">{esc(title)}</div><div class="top-right">{topuser}{lang_link}{logout}</div></header><div class="content">{flashes}{content}<div class="footer">{esc(self.t("footer"))}</div></div></main></div></body></html>'''
        self.send(html_doc)
    def csrf_field(self): return f'<input type="hidden" name="csrf" value="{esc(self.session()["csrf"])}">'
    def require_login(self):
        if not self.current_user(): self.redirect("/login"); return False
        return True
    def do_GET(self): self.dispatch("GET")
    def do_POST(self): self.dispatch("POST")
    def dispatch(self, method):
        parsed=urlparse(self.path); path=parsed.path; qs=parse_qs(parsed.query)
        s=self.session()
        if path=="/language":
            s["lang"] = "en" if qs.get("lang",["fa"])[0]=="en" else "fa"
            self.redirect(self.headers.get("Referer","/")); return
        if path=="/login":
            if method=="POST":
                data=self.body_data()
                if not self.valid_csrf(data): self.send(self.login_page(self.t("csrf_error")),403); return
                user=query_one("SELECT * FROM users WHERE username=?",(data.get("username",""),))
                if user and verify_password(data.get("password",""),user["password_hash"]):
                    # Rotate the session identifier after authentication.
                    new_sid = secrets.token_urlsafe(32)
                    new_session = {"csrf":secrets.token_urlsafe(24), "lang":s.get("lang","fa"), "flash":[], "user_id":user["id"]}
                    SESSIONS[new_sid] = new_session
                    SESSIONS.pop(getattr(self,"_sid",None),None)
                    self._sid = new_sid; self._session = new_session; self._new_cookie = new_sid
                    self.flash(self.t("welcome")+"، "+user["full_name"]); self.redirect("/"); return
                self.send(self.login_page(self.t("login_error")),401); return
            self.send(self.login_page()); return
        if path=="/logout" and method=="POST":
            data=self.body_data()
            if not self.valid_csrf(data): self.send(self.login_page(self.t("csrf_error")),403); return
            s.pop("user_id",None); self.redirect("/login"); return
        if not self.require_login(): return
        if method=="POST":
            data=self.body_data()
            if not self.valid_csrf(data): self.page(self.t("error"),f'<div class="notice">{esc(self.t("csrf_error"))}</div>'); return
        try:
            if path=="/": self.dashboard()
            elif path=="/customers": self.customers(method)
            elif path=="/suppliers": self.suppliers(method)
            elif path=="/factories": self.factories(method)
            elif path=="/products": self.products(method)
            elif path=="/rolls": self.rolls(method)
            elif path=="/orders": self.orders()
            elif path=="/orders/new": self.new_order(method)
            elif re.fullmatch(r"/invoices/\d+",path): self.invoice(int(path.rsplit("/",1)[1]))
            elif path=="/payments": self.payments(method)
            elif path=="/checks": self.checks()
            elif re.fullmatch(r"/checks/\d+/(clear|bounce)",path) and method=="POST": self.update_check(int(path.split("/")[2]),path.split("/")[3])
            elif path=="/reports": self.reports()
            elif path=="/settings": self.settings(method)
            else: self.page("۴۰۴",'<div class="panel">صفحه موردنظر پیدا نشد.</div>')
        except Exception as exc:
            print("APPLICATION ERROR:",repr(exc))
            self.page(self.t("error"),f'<div class="notice">خطایی در پردازش درخواست رخ داد. اطلاعات واردشده را بررسی و دوباره تلاش کنید.</div><div class="subtle">کد خطا در پنجره اجرای برنامه ثبت شده است.</div>')
    def valid_csrf(self,data): return hmac.compare_digest(str(data.get("csrf","")),str(self.session().get("csrf","")))
    def login_page(self,error=""):
        s=self.session(); lang=s.get("lang","fa"); direction="rtl" if lang=="fa" else "ltr"
        en_label="English" if lang=="fa" else "فارسی"
        err=f'<div class="flash error">{esc(error)}</div>' if error else ""
        return f'''<!doctype html><html lang="{lang}" dir="{direction}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(self.t("login"))} | MATIN TEXTILE</title><style>{CSS}</style></head><body><div class="login-wrap"><div class="login-card"><div class="login-brand"><div class="brand-en">MATIN TEXTILE</div><div class="brand-fa">قماش متین</div><div class="subtle">{ "Textile & Apparel Management" if lang=="en" else "سامانه جامع مدیریت نساجی و پوشاک"}</div></div>{err}<form method="post" action="/login">{self.csrf_field()}<div class="field"><label>{esc(self.t("username"))}</label><input name="username" required autocomplete="username" value=""></div><div class="field"><label>{esc(self.t("password"))}</label><input name="password" type="password" required autocomplete="current-password"></div><button class="btn">{esc(self.t("login"))}</button></form><div class="demo-creds"><a href="/language?lang={"en" if lang=="fa" else "fa"}">{en_label}</a></div></div></div></body></html>'''
    def dashboard(self):
        lang=self.session().get("lang","fa")
        stats=query_one("""SELECT (SELECT COUNT(*) FROM customers) customers,(SELECT COUNT(*) FROM suppliers) suppliers,
          (SELECT COUNT(*) FROM products WHERE is_active=1) products,(SELECT COUNT(*) FROM rolls WHERE status='available') rolls,
          (SELECT COALESCE(SUM(total),0) FROM invoices) sales,
          (SELECT COALESCE(SUM(i.total),0)-COALESCE((SELECT SUM(amount) FROM payments WHERE status='cleared'),0) FROM invoices i) receivables,
          (SELECT COUNT(*) FROM checks WHERE status='pending') checks""")
        recent=query_all("SELECT o.id,o.order_no,o.order_date,c.name customer,i.invoice_no,i.total FROM orders o JOIN customers c ON c.id=o.customer_id JOIN invoices i ON i.order_id=o.id ORDER BY o.id DESC LIMIT 6")
        cards=[("customers_count",stats["customers"],"/customers"),("suppliers_count",stats["suppliers"],"/suppliers"),("products_count",stats["products"],"/products"),("available_rolls",stats["rolls"],"/rolls"),("open_receivables",money(stats["receivables"],lang)+(" تومان" if lang=="fa" else " Toman"),"/reports"),("sales_total",money(stats["sales"],lang)+(" تومان" if lang=="fa" else " Toman"),"/orders")]
        card_html="".join(f'<a class="metric {"gold" if i in (4,5) else ""}" href="{href}"><div class="label">{esc(self.t(k))}</div><div class="value">{esc(v)}</div><div class="hint">MATIN TEXTILE</div></a>' for i,(k,v,href) in enumerate(cards))
        rows="".join(f'<tr><td>{esc(o["order_no"])}</td><td>{esc(o["order_date"])}</td><td>{esc(o["customer"])}</td><td>{esc(o["invoice_no"])}</td><td>{money(o["total"],lang)}</td><td><a class="btn light small" href="/invoices/{o["id"]}">{esc(self.t("invoice"))}</a></td></tr>' for o in recent)
        if not rows: rows=f'<tr><td colspan="6" class="empty">{esc(self.t("no_data"))}</td></tr>'
        quick=f'''<div class="quick"><a href="/customers">＋ {esc(self.t("new_customer"))}</a><a href="/products">＋ {esc(self.t("new_product"))}</a><a href="/rolls">＋ {esc(self.t("new_roll"))}</a><a href="/orders/new">＋ {esc(self.t("new_order"))}</a><a href="/shop/">درگاه مشتریان ↗</a><a href="/shop/admin">بررسی سفارش‌های اینترنتی</a></div>'''
        content=f'''<div class="eyebrow">MATIN TEXTILE / {esc(self.t("dashboard"))}</div><h1 class="page-title">{esc(self.t("welcome"))} — قماش متین</h1><div class="subtle">{esc(self.t("overview"))}</div><div class="notice">{esc(self.t("demo_notice"))}</div><div class="grid">{card_html}</div><div class="two-col"><section class="panel"><div class="panel-head"><h2>{esc(self.t("recent_orders"))}</h2><a class="btn light small" href="/orders">{esc(self.t("orders"))}</a></div><div class="table-wrap"><table><tr><th>{esc(self.t("order_no"))}</th><th>{esc(self.t("date"))}</th><th>{esc(self.t("customer"))}</th><th>{esc(self.t("invoice_no"))}</th><th>{esc(self.t("total"))}</th><th></th></tr>{rows}</table></div></section><section class="panel"><div class="panel-head"><h2>{esc(self.t("quick_actions"))}</h2><span class="pill gold">{money(stats["checks"],lang)} {esc(self.t("open_checks"))}</span></div>{quick}<div class="notice" style="margin-bottom:0">درگاه مشتریان از همین سامانه در دسترس است؛ درخواست‌های ورودی را از «بررسی سفارش‌های اینترنتی» مشاهده کنید.</div></section></div>'''
        self.page(self.t("dashboard"),content,"/")
    def customers(self,method):
        if method=="POST":
            d=self.body_data(); name=d.get("name","").strip()
            if not name: self.flash("نام مشتری الزامی است.",True); self.redirect("/customers"); return
            conn=connect(); conn.execute("INSERT INTO customers(code,name,phone,email,city,address,credit_limit,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (f"C-{datetime.now().strftime('%y%m%d%H%M%S')}",name,d.get("phone",""),d.get("email",""),d.get("city",""),d.get("address",""),max(0,int(d.get("credit_limit") or 0)),date.today().isoformat())); conn.commit(); conn.close()
            self.flash(self.t("saved")); self.redirect("/customers"); return
        lang=self.session().get("lang","fa"); rows=query_all("SELECT * FROM customers ORDER BY id DESC")
        table="".join(f'<tr><td>{esc(r["code"])}</td><td><b>{esc(r["name"])}</b></td><td>{esc(r["phone"])}</td><td>{esc(r["city"])}</td><td>{money(r["credit_limit"],lang)}</td><td><span class="pill green">{esc(self.t("active"))}</span></td></tr>' for r in rows) or f'<tr><td colspan="6" class="empty">{esc(self.t("no_data"))}</td></tr>'
        form=f'''<form method="post" action="/customers">{self.csrf_field()}<div class="form-grid"><div class="field"><label>{esc(self.t("name"))} *</label><input name="name" required></div><div class="field"><label>{esc(self.t("phone"))}</label><input name="phone"></div><div class="field"><label>{esc(self.t("email"))}</label><input name="email" type="email"></div><div class="field"><label>{esc(self.t("city"))}</label><input name="city"></div><div class="field"><label>{esc(self.t("credit_limit"))}</label><input name="credit_limit" type="number" min="0" value="0"></div><div class="field"><label>{esc(self.t("address"))}</label><input name="address"></div></div><div class="form-actions"><button class="btn">{esc(self.t("new_customer"))}</button></div></form>'''
        self.page(self.t("customers"),f'<div class="eyebrow">CRM</div><h1 class="page-title">{esc(self.t("customers"))}</h1><section class="panel"><div class="panel-head"><h2>{esc(self.t("new_customer"))}</h2></div>{form}</section><section class="panel"><div class="panel-head"><h2>{esc(self.t("customers"))} ({money(len(rows),lang)})</h2></div><div class="table-wrap"><table><tr><th>{esc(self.t("code"))}</th><th>{esc(self.t("name"))}</th><th>{esc(self.t("phone"))}</th><th>{esc(self.t("city"))}</th><th>{esc(self.t("credit_limit"))}</th><th>{esc(self.t("status"))}</th></tr>{table}</table></div></section>',"/customers")
    def suppliers(self,method):
        if method=="POST":
            d=self.body_data(); name=d.get("name","").strip()
            if not name: self.flash("نام تأمین‌کننده الزامی است.",True); self.redirect("/suppliers"); return
            conn=connect(); conn.execute("INSERT INTO suppliers(code,name,country,phone,email,city,notes) VALUES(?,?,?,?,?,?,?)",
                (f"SUP-{datetime.now().strftime('%y%m%d%H%M%S')}",name,d.get("country","ایران"),d.get("phone",""),d.get("email",""),d.get("city",""),d.get("notes",""))); conn.commit(); conn.close()
            self.flash(self.t("saved")); self.redirect("/suppliers"); return
        rows=query_all("SELECT * FROM suppliers ORDER BY id DESC")
        table="".join(f'<tr><td>{esc(r["code"])}</td><td><b>{esc(r["name"])}</b></td><td>{esc(r["country"])}</td><td>{esc(r["city"])}</td><td>{esc(r["phone"])}</td></tr>' for r in rows) or f'<tr><td colspan="5" class="empty">{esc(self.t("no_data"))}</td></tr>'
        form=f'''<form method="post" action="/suppliers">{self.csrf_field()}<div class="form-grid"><div class="field"><label>{esc(self.t("name"))} *</label><input name="name" required></div><div class="field"><label>کشور / Country</label><input name="country" value="ایران"></div><div class="field"><label>{esc(self.t("phone"))}</label><input name="phone"></div><div class="field"><label>{esc(self.t("email"))}</label><input name="email" type="email"></div><div class="field"><label>{esc(self.t("city"))}</label><input name="city"></div><div class="field"><label>{esc(self.t("notes"))}</label><input name="notes"></div></div><div class="form-actions"><button class="btn">{esc(self.t("create"))}</button></div></form>'''
        self.page(self.t("suppliers"),f'<h1 class="page-title">{esc(self.t("suppliers"))}</h1><section class="panel"><h2>{esc(self.t("create"))}</h2>{form}</section><section class="panel"><div class="table-wrap"><table><tr><th>{esc(self.t("code"))}</th><th>{esc(self.t("name"))}</th><th>کشور</th><th>{esc(self.t("city"))}</th><th>{esc(self.t("phone"))}</th></tr>{table}</table></div></section>',"/suppliers")
    def factories(self,method):
        if method=="POST":
            d=self.body_data(); name=d.get("name","").strip()
            if not name: self.flash("نام کارخانه الزامی است.",True); self.redirect("/factories"); return
            conn=connect(); conn.execute("INSERT INTO factories(code,name,city,specialty,contact,phone) VALUES(?,?,?,?,?,?)",(f"F-{datetime.now().strftime('%y%m%d%H%M%S')}",name,d.get("city",""),d.get("specialty",""),d.get("contact",""),d.get("phone",""))); conn.commit(); conn.close(); self.flash(self.t("saved")); self.redirect("/factories"); return
        rows=query_all("SELECT * FROM factories ORDER BY id")
        table="".join(f'<tr><td>{esc(r["code"])}</td><td><b>{esc(r["name"])}</b></td><td>{esc(r["city"])}</td><td>{esc(r["specialty"])}</td><td>{esc(r["contact"])}</td><td>{esc(r["phone"])}</td></tr>' for r in rows) or f'<tr><td colspan="6" class="empty">{esc(self.t("no_data"))}</td></tr>'
        form=f'''<form method="post" action="/factories">{self.csrf_field()}<div class="form-grid"><div class="field"><label>{esc(self.t("name"))} *</label><input name="name" required></div><div class="field"><label>{esc(self.t("city"))}</label><input name="city"></div><div class="field"><label>تخصص / Specialty</label><input name="specialty"></div><div class="field"><label>{esc(self.t("contact"))}</label><input name="contact"></div><div class="field"><label>{esc(self.t("phone"))}</label><input name="phone"></div></div><div class="form-actions"><button class="btn">{esc(self.t("create"))}</button></div></form>'''
        self.page(self.t("factories"),f'<h1 class="page-title">{esc(self.t("factories"))}</h1><section class="panel"><h2>ثبت کارخانه / پیمانکار</h2>{form}</section><section class="panel"><div class="table-wrap"><table><tr><th>{esc(self.t("code"))}</th><th>{esc(self.t("name"))}</th><th>{esc(self.t("city"))}</th><th>تخصص</th><th>{esc(self.t("contact"))}</th><th>{esc(self.t("phone"))}</th></tr>{table}</table></div></section>',"/factories")
    def products(self,method):
        if method=="POST":
            d=self.body_data(); name=d.get("name","").strip(); code=d.get("code","").strip()
            try:
                if not name or not code: raise ValueError()
                conn=connect(); conn.execute("INSERT INTO products(code,name,category,fiber,width_cm,color,unit_price) VALUES(?,?,?,?,?,?,?)",(code,name,d.get("category","پارچه"),d.get("fiber",""),float(d.get("width_cm") or 0),d.get("color",""),int(d.get("unit_price") or 0))); conn.commit(); conn.close(); self.flash(self.t("saved"))
            except sqlite3.IntegrityError: self.flash("کد محصول تکراری است.",True)
            except Exception: self.flash(self.t("invalid_amount"),True)
            self.redirect("/products"); return
        lang=self.session().get("lang","fa"); rows=query_all("SELECT * FROM products ORDER BY id DESC")
        table="".join(f'<tr><td>{esc(r["code"])}</td><td><b>{esc(r["name"])}</b></td><td>{esc(r["category"])}</td><td>{esc(r["fiber"])}</td><td>{esc(r["width_cm"])}</td><td>{esc(r["color"])}</td><td>{money(r["unit_price"],lang)}</td></tr>' for r in rows) or f'<tr><td colspan="7" class="empty">{esc(self.t("no_data"))}</td></tr>'
        form=f'''<form method="post" action="/products">{self.csrf_field()}<div class="form-grid"><div class="field"><label>{esc(self.t("product_code"))} *</label><input name="code" required placeholder="FAB-006"></div><div class="field"><label>{esc(self.t("name"))} *</label><input name="name" required></div><div class="field"><label>{esc(self.t("category"))}</label><input name="category" value="پارچه"></div><div class="field"><label>{esc(self.t("fiber"))}</label><input name="fiber"></div><div class="field"><label>{esc(self.t("width"))}</label><input name="width_cm" type="number" step="0.1" min="0"></div><div class="field"><label>{esc(self.t("color"))}</label><input name="color"></div><div class="field"><label>{esc(self.t("unit_price"))}</label><input name="unit_price" type="number" min="0" value="0"></div></div><div class="form-actions"><button class="btn">{esc(self.t("new_product"))}</button></div></form>'''
        self.page(self.t("products"),f'<h1 class="page-title">{esc(self.t("products"))}</h1><section class="panel"><h2>{esc(self.t("new_product"))}</h2>{form}</section><section class="panel"><div class="table-wrap"><table><tr><th>{esc(self.t("product_code"))}</th><th>{esc(self.t("name"))}</th><th>{esc(self.t("category"))}</th><th>{esc(self.t("fiber"))}</th><th>{esc(self.t("width"))}</th><th>{esc(self.t("color"))}</th><th>{esc(self.t("unit_price"))}</th></tr>{table}</table></div></section>',"/products")
    def rolls(self,method):
        if method=="POST":
            d=self.body_data()
            try:
                code=d.get("code","").strip(); product_id=int(d.get("product_id") or 0); length=float(d.get("length_m") or 0)
                if not code or not product_id or length<=0: raise ValueError()
                conn=connect(); conn.execute("INSERT INTO rolls(code,product_id,dye_lot_id,length_m,warehouse,status,notes) VALUES(?,?,?,?,?,'available',?)",(code,product_id,int(d.get("dye_lot_id") or 0) or None,length,d.get("warehouse","انبار مرکزی"),d.get("notes",""))); conn.commit(); conn.close(); self.flash(self.t("saved"))
            except sqlite3.IntegrityError: self.flash("شناسه رول تکراری است.",True)
            except Exception: self.flash(self.t("invalid_amount"),True)
            self.redirect("/rolls"); return
        lang=self.session().get("lang","fa"); products=query_all("SELECT id,name,code FROM products WHERE is_active=1 ORDER BY name"); lots=query_all("SELECT id,code,color FROM dye_lots ORDER BY id DESC")
        rows=query_all("SELECT r.*,p.name product,d.code lot_code,d.color lot_color FROM rolls r JOIN products p ON p.id=r.product_id LEFT JOIN dye_lots d ON d.id=r.dye_lot_id ORDER BY r.id DESC")
        status_map={"available":self.t("available"),"reserved":self.t("reserved"),"sold":self.t("sold")}
        table="".join(f'<tr><td><b>{esc(r["code"])}</b></td><td>{esc(r["product"])}</td><td>{esc(r["lot_code"] or "—")}</td><td>{esc(r["lot_color"] or "—")}</td><td>{money(r["length_m"],lang)}</td><td>{esc(r["warehouse"])}</td><td><span class="pill {"green" if r["status"]=="available" else "gold"}">{esc(status_map.get(r["status"],r["status"]))}</span></td></tr>' for r in rows) or f'<tr><td colspan="7" class="empty">{esc(self.t("no_data"))}</td></tr>'
        p_opts="".join(f'<option value="{p["id"]}">{esc(p["code"])} — {esc(p["name"])}</option>' for p in products)
        l_opts='<option value="">—</option>'+"".join(f'<option value="{x["id"]}">{esc(x["code"])} — {esc(x["color"])}</option>' for x in lots)
        form=f'''<form method="post" action="/rolls">{self.csrf_field()}<div class="form-grid"><div class="field"><label>{esc(self.t("roll_code"))} *</label><input name="code" required placeholder="R-6001"></div><div class="field"><label>{esc(self.t("product"))} *</label><select name="product_id" required>{p_opts}</select></div><div class="field"><label>{esc(self.t("dye_lot"))}</label><select name="dye_lot_id">{l_opts}</select></div><div class="field"><label>{esc(self.t("meters"))} *</label><input name="length_m" type="number" step="0.1" min="0.1" required></div><div class="field"><label>{esc(self.t("warehouse"))}</label><input name="warehouse" value="انبار مرکزی"></div><div class="field"><label>{esc(self.t("notes"))}</label><input name="notes"></div></div><div class="form-actions"><button class="btn">{esc(self.t("new_roll"))}</button></div></form>'''
        self.page(self.t("rolls"),f'<h1 class="page-title">{esc(self.t("rolls"))}</h1><section class="panel"><h2>{esc(self.t("new_roll"))}</h2>{form}</section><section class="panel"><div class="panel-head"><h2>رول‌ها و بچ‌های رنگرزی</h2><span class="pill">{money(len(rows),lang)} رول</span></div><div class="table-wrap"><table><tr><th>{esc(self.t("roll_code"))}</th><th>{esc(self.t("product"))}</th><th>{esc(self.t("dye_lot"))}</th><th>{esc(self.t("color"))}</th><th>{esc(self.t("meters"))}</th><th>{esc(self.t("warehouse"))}</th><th>{esc(self.t("roll_status"))}</th></tr>{table}</table></div></section>',"/rolls")
    def orders(self):
        lang=self.session().get("lang","fa"); rows=query_all("SELECT o.id,o.order_no,o.order_date,o.status,c.name customer,p.name product,oi.quantity_m,oi.unit_price,oi.total,r.code roll_code,i.invoice_no,i.total invoice_total FROM orders o JOIN customers c ON c.id=o.customer_id JOIN order_items oi ON oi.order_id=o.id JOIN products p ON p.id=oi.product_id LEFT JOIN rolls r ON r.id=oi.roll_id JOIN invoices i ON i.order_id=o.id ORDER BY o.id DESC")
        table="".join(f'<tr><td>{esc(r["order_no"])}</td><td>{esc(r["order_date"])}</td><td>{esc(r["customer"])}</td><td>{esc(r["product"])}</td><td>{money(r["quantity_m"],lang)}</td><td>{esc(r["roll_code"] or "در انتظار تخصیص")}</td><td>{money(r["invoice_total"],lang)}</td><td><a class="btn light small" href="/invoices/{r["id"]}">{esc(r["invoice_no"])}</a></td></tr>' for r in rows) or f'<tr><td colspan="8" class="empty">{esc(self.t("no_data"))}</td></tr>'
        self.page(self.t("orders"),f'<div class="panel-head"><div><h1 class="page-title">{esc(self.t("orders"))}</h1><div class="subtle">ثبت سفارش، صدور فاکتور و پیگیری مانده حساب</div></div><a class="btn" href="/orders/new">＋ {esc(self.t("new_order"))}</a></div><section class="panel"><div class="table-wrap"><table><tr><th>{esc(self.t("order_no"))}</th><th>{esc(self.t("date"))}</th><th>{esc(self.t("customer"))}</th><th>{esc(self.t("product"))}</th><th>{esc(self.t("meters"))}</th><th>{esc(self.t("roll_code"))}</th><th>{esc(self.t("total"))}</th><th>{esc(self.t("invoice"))}</th></tr>{table}</table></div></section>',"/orders")
    def new_order(self,method):
        if method=="POST":
            d=self.body_data()
            try:
                customer_id=int(d.get("customer_id") or 0); product_id=int(d.get("product_id") or 0); roll_id=int(d.get("roll_id") or 0) or None
                unit_price=int(d.get("unit_price") or 0); discount=int(d.get("discount") or 0)
                if not customer_id or not product_id or unit_price<=0 or discount<0: raise ValueError()
                conn=connect(); customer=conn.execute("SELECT * FROM customers WHERE id=?",(customer_id,)).fetchone(); product=conn.execute("SELECT * FROM products WHERE id=?",(product_id,)).fetchone()
                if not customer or not product: raise ValueError()
                roll=None
                if roll_id:
                    roll=conn.execute("SELECT * FROM rolls WHERE id=?",(roll_id,)).fetchone()
                    if not roll or roll["status"]!="available" or roll["product_id"]!=product_id:
                        conn.close(); self.flash(self.t("invalid_roll"),True); self.redirect("/orders/new"); return
                    qty=float(roll["length_m"])
                else:
                    qty=float(d.get("quantity_m") or 0)
                total=int(round(qty*unit_price))-discount
                if qty<=0 or total<=0: raise ValueError()
                used=conn.execute("SELECT COALESCE(SUM(i.total),0)-COALESCE((SELECT SUM(p.amount) FROM payments p JOIN invoices iv ON iv.id=p.invoice_id JOIN orders oo ON oo.id=iv.order_id WHERE oo.customer_id=? AND p.status='cleared'),0) FROM invoices i JOIN orders o ON o.id=i.order_id WHERE o.customer_id=?",(customer_id,customer_id)).fetchone()[0]
                remaining=int(customer["credit_limit"])-int(used or 0)
                override=d.get("override_credit")=="1"
                if total>remaining and not override:
                    conn.close(); self.flash(self.t("credit_exceeded")+" "+self.t("cash_only"),True); self.redirect("/orders/new"); return
                order_no=f"ORD-{datetime.now().strftime('%y%m%d%H%M%S')}"
                now=datetime.now().isoformat(timespec="minutes")
                cur=conn.execute("INSERT INTO orders(order_no,customer_id,order_date,status,notes,created_by) VALUES(?,?,?,?,?,?)",
                                 (order_no,customer_id,date.today().isoformat(),"ثبت‌شده" if roll_id else "در انتظار تخصیص رول",d.get("notes",""),self.current_user()["id"]))
                oid=cur.lastrowid
                conn.execute("INSERT INTO order_items(order_id,product_id,roll_id,quantity_m,unit_price,discount,total) VALUES(?,?,?,?,?,?,?)",
                             (oid,product_id,roll_id,qty,unit_price,discount,total))
                if roll_id: conn.execute("UPDATE rolls SET status='reserved' WHERE id=?",(roll_id,))
                inv_no=f"MT-{date.today().strftime('%Y%m%d')}-{oid:04d}"
                cur=conn.execute("INSERT INTO invoices(invoice_no,order_id,issued_at,status,total,currency) VALUES(?,?,?,?,?,?)",(inv_no,oid,now,"issued",total,"TOMAN"))
                iid=cur.lastrowid
                if override: conn.execute("INSERT INTO audit_logs(user_id,event,details,created_at) VALUES(?,?,?,?)",(self.current_user()["id"],"credit_override",f"customer={customer_id}; invoice={inv_no}; remaining={remaining}; total={total}",now))
                conn.commit(); conn.close(); self.flash(self.t("invoice_created")); self.redirect(f"/invoices/{iid}"); return
            except Exception as exc:
                print("ORDER CREATE ERROR:", repr(exc))
                try: conn.rollback(); conn.close()
                except Exception: pass
                self.flash(self.t("invalid_amount"),True); self.redirect("/orders/new"); return
        lang=self.session().get("lang","fa"); customers=query_all("SELECT id,name,credit_limit FROM customers WHERE is_active=1 ORDER BY name"); products=query_all("SELECT id,code,name,unit_price FROM products WHERE is_active=1 ORDER BY name"); rolls=query_all("SELECT id,code,product_id,length_m FROM rolls WHERE status='available' ORDER BY code")
        c_opts="".join(f'<option value="{c["id"]}">{esc(c["name"])} — اعتبار {money(c["credit_limit"],lang)}</option>' for c in customers)
        p_opts="".join(f'<option value="{p["id"]}" data-price="{p["unit_price"]}">{esc(p["code"])} — {esc(p["name"])}</option>' for p in products)
        r_opts='<option value="">بدون تخصیص در این مرحله</option>'+"".join(f'<option value="{r["id"]}" data-product="{r["product_id"]}" data-length="{r["length_m"]}">{esc(r["code"])} — {esc(r["length_m"])} متر</option>' for r in rolls)
        script='''<script>function setProduct(){let p=document.getElementById('product');let o=p.options[p.selectedIndex];document.getElementById('unit_price').value=o.dataset.price||0;filterRolls()}function filterRolls(){let p=document.getElementById('product').value;let s=document.getElementById('roll');for(let o of s.options){if(!o.value){o.hidden=false;continue}o.hidden=(o.dataset.product!==p)}if(s.value){let o=s.options[s.selectedIndex];document.getElementById('quantity_m').value=o.dataset.length||''}}function setRoll(){let s=document.getElementById('roll');if(s.value){let o=s.options[s.selectedIndex];document.getElementById('quantity_m').value=o.dataset.length||''}}</script>'''
        form=f'''<form method="post" action="/orders/new">{self.csrf_field()}<div class="form-grid"><div class="field"><label>{esc(self.t("customer"))} *</label><select name="customer_id" required>{c_opts}</select></div><div class="field"><label>{esc(self.t("product"))} *</label><select id="product" name="product_id" required onchange="setProduct()">{p_opts}</select></div><div class="field"><label>{esc(self.t("roll_optional"))}</label><select id="roll" name="roll_id" onchange="setRoll()">{r_opts}</select></div><div class="field"><label>{esc(self.t("quantity"))} *</label><input id="quantity_m" name="quantity_m" type="number" step="0.1" min="0.1" value="1" required></div><div class="field"><label>{esc(self.t("unit_price"))} *</label><input id="unit_price" name="unit_price" type="number" min="1" value="{products[0]["unit_price"] if products else 0}" required></div><div class="field"><label>{esc(self.t("discount"))}</label><input name="discount" type="number" min="0" value="0"></div><div class="field full"><label>{esc(self.t("notes"))}</label><input name="notes"></div></div><div class="notice">در این نسخه، انتخاب یک رول به معنی رزرو کل همان رول است. اگر رول انتخاب نشود، سفارش در وضعیت «در انتظار تخصیص رول» ثبت می‌شود.</div><label class="checkline"><input type="checkbox" name="override_credit" value="1"> {esc(self.t("override_credit"))}</label><div class="form-actions"><button class="btn">{esc(self.t("new_order"))} و صدور فاکتور</button><a class="btn ghost" href="/orders">{esc(self.t("cancel"))}</a></div></form>{script}'''
        self.page(self.t("new_order"),f'<h1 class="page-title">{esc(self.t("new_order"))}</h1><div class="subtle">فاکتور آزمایشی پس از ثبت سفارش به‌صورت خودکار ایجاد می‌شود.</div><section class="panel">{form}</section>',"/orders")
    def invoice(self,iid):
        lang=self.session().get("lang","fa")
        row=query_one("SELECT i.*,o.order_no,o.order_date,c.name customer,c.phone,c.city,c.address,p.code product_code,p.name product,p.color,oi.quantity_m,oi.unit_price,oi.discount,oi.total item_total,r.code roll_code,d.code dye_code FROM invoices i JOIN orders o ON o.id=i.order_id JOIN customers c ON c.id=o.customer_id JOIN order_items oi ON oi.order_id=o.id JOIN products p ON p.id=oi.product_id LEFT JOIN rolls r ON r.id=oi.roll_id LEFT JOIN dye_lots d ON d.id=r.dye_lot_id WHERE i.id=?",(iid,))
        if not row: self.page(self.t("invoice"),'<div class="panel">فاکتور پیدا نشد.</div>'); return
        payments=query_all("SELECT * FROM payments WHERE invoice_id=? ORDER BY id",(iid,)); paid=sum(p["amount"] for p in payments if p["status"]=="cleared"); balance=row["total"]-paid
        currency="تومان" if lang=="fa" else "Toman"
        pay_rows="".join(f'<tr><td>{esc(p["paid_at"])}</td><td>{esc(self.t(p["method"]) if p["method"] in ("cash","card","transfer","cheque") else p["method"])}</td><td>{money(p["amount"],lang)}</td><td>{esc(self.t(p["status"]) if p["status"] in ("pending","cleared","bounced") else p["status"])}</td></tr>' for p in payments) or '<tr><td colspan="4">—</td></tr>'
        content=f'''<div class="actions no-print" style="margin-bottom:14px"><button class="btn" onclick="window.print()">⎙ {esc(self.t("print"))}</button><a class="btn ghost" href="/orders">{esc(self.t("back"))}</a><a class="btn light" href="/payments">{esc(self.t("add_payment"))}</a></div><div class="invoice"><div class="invoice-head"><div class="invoice-brand">MATIN TEXTILE <span>قماش متین</span><small style="font-size:11px;color:#667085;font-weight:400">سامانه مدیریت نساجی، پارچه و پوشاک</small></div><div class="invoice-meta"><b>{esc(self.t("invoice"))}</b><br>{esc(self.t("invoice_no"))}: {esc(row["invoice_no"])}<br>{esc(self.t("date"))}: {esc(row["issued_at"])}<br>{esc(self.t("order_no"))}: {esc(row["order_no"])}</div></div><div class="invoice-parties"><div><h3>فروشنده / Seller</h3><b>MATIN TEXTILE — قماش متین</b><br>فاکتور نمونه نسخه آزمایشی</div><div><h3>{esc(self.t("customer"))} / Bill to</h3><b>{esc(row["customer"])}</b><br>{esc(row["phone"])}<br>{esc(row["city"])} — {esc(row["address"])}</div></div><div class="table-wrap"><table><tr><th>ردیف</th><th>{esc(self.t("product"))}</th><th>{esc(self.t("color"))}</th><th>{esc(self.t("roll_code"))}</th><th>{esc(self.t("dye_lot"))}</th><th>{esc(self.t("meters"))}</th><th>{esc(self.t("unit_price"))}</th><th>{esc(self.t("total"))}</th></tr><tr><td>۱</td><td>{esc(row["product_code"])} — {esc(row["product"])}</td><td>{esc(row["color"])}</td><td>{esc(row["roll_code"] or "در انتظار تخصیص")}</td><td>{esc(row["dye_code"] or "—")}</td><td>{money(row["quantity_m"],lang)}</td><td>{money(row["unit_price"],lang)}</td><td>{money(row["item_total"],lang)}</td></tr></table></div><div class="invoice-total"><div><span>{esc(self.t("total"))}</span><b>{money(row["total"],lang)} {currency}</b></div><div><span>{esc(self.t("paid"))}</span><b>{money(paid,lang)} {currency}</b></div><div><span>{esc(self.t("balance"))}</span><b>{money(balance,lang)} {currency}</b></div></div><section style="margin-top:24px"><h3 style="font-size:13px">سوابق دریافت</h3><div class="table-wrap"><table><tr><th>{esc(self.t("date"))}</th><th>{esc(self.t("method"))}</th><th>{esc(self.t("amount"))}</th><th>{esc(self.t("status"))}</th></tr>{pay_rows}</table></div></section><div class="invoice-note">{esc(self.t("invoice_note"))}</div></div>'''
        self.page(self.t("invoice")+" "+row["invoice_no"],content,"/orders")
    def payments(self,method):
        if method=="POST":
            d=self.body_data()
            try:
                invoice_id=int(d.get("invoice_id") or 0); amount=int(d.get("amount") or 0); payment_method=d.get("method","cash")
                if amount<=0 or payment_method not in ("cash","card","transfer","cheque"): raise ValueError()
                inv=query_one("SELECT * FROM invoices WHERE id=?",(invoice_id,))
                if not inv or amount>invoice_balance(invoice_id): raise ValueError()
                conn=connect(); status="pending" if payment_method=="cheque" else "cleared"
                conn.execute("INSERT INTO payments(invoice_id,paid_at,amount,method,status,reference,notes) VALUES(?,?,?,?,?,?,?)",(invoice_id,datetime.now().isoformat(timespec="minutes"),amount,payment_method,status,d.get("reference",""),d.get("notes","")))
                if payment_method=="cheque":
                    pid=conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                    if not d.get("check_no") or not d.get("due_date"): raise ValueError()
                    conn.execute("INSERT INTO checks(payment_id,check_no,bank,due_date,status) VALUES(?,?,?,?,?)",(pid,d.get("check_no"),d.get("bank",""),d.get("due_date"),"pending"))
                conn.commit(); conn.close(); self.flash(self.t("payment_saved")); self.redirect("/payments"); return
            except Exception:
                try: conn.rollback(); conn.close()
                except Exception: pass
                self.flash(self.t("invalid_amount"),True); self.redirect("/payments"); return
        lang=self.session().get("lang","fa"); invoices=query_all("SELECT i.id,i.invoice_no,i.total,o.customer_id,c.name customer FROM invoices i JOIN orders o ON o.id=i.order_id JOIN customers c ON c.id=o.customer_id ORDER BY i.id DESC")
        options="".join(f'<option value="{i["id"]}">{esc(i["invoice_no"])} — {esc(i["customer"])} — مانده {money(invoice_balance(i["id"]),lang)}</option>' for i in invoices if invoice_balance(i["id"])>0)
        rows=query_all("SELECT p.*,i.invoice_no,c.name customer FROM payments p JOIN invoices i ON i.id=p.invoice_id JOIN orders o ON o.id=i.order_id JOIN customers c ON c.id=o.customer_id ORDER BY p.id DESC")
        table="".join(f'<tr><td>{esc(p["paid_at"])}</td><td>{esc(p["invoice_no"])}</td><td>{esc(p["customer"])}</td><td>{esc(self.t(p["method"]))}</td><td>{money(p["amount"],lang)}</td><td><span class="pill {"green" if p["status"]=="cleared" else "gold"}">{esc(self.t(p["status"]))}</span></td><td>{esc(p["reference"] or "—")}</td></tr>' for p in rows) or f'<tr><td colspan="7" class="empty">{esc(self.t("no_data"))}</td></tr>'
        form=f'''<form method="post" action="/payments">{self.csrf_field()}<div class="form-grid"><div class="field full"><label>{esc(self.t("invoice"))} *</label><select name="invoice_id" required>{options}</select></div><div class="field"><label>{esc(self.t("amount"))} *</label><input name="amount" type="number" min="1" required></div><div class="field"><label>{esc(self.t("method"))} *</label><select name="method" id="method" onchange="document.getElementById('cheque-fields').hidden=this.value!=='cheque'"><option value="cash">{esc(self.t("cash"))}</option><option value="card">{esc(self.t("card"))}</option><option value="transfer">{esc(self.t("transfer"))}</option><option value="cheque">{esc(self.t("cheque"))}</option></select></div><div class="field"><label>{esc(self.t("reference"))}</label><input name="reference"></div></div><div id="cheque-fields" hidden class="form-grid" style="margin-top:12px"><div class="field"><label>{esc(self.t("check_no"))}</label><input name="check_no"></div><div class="field"><label>{esc(self.t("bank"))}</label><input name="bank"></div><div class="field"><label>{esc(self.t("due_date"))}</label><input name="due_date" type="date"></div></div><div class="form-actions"><button class="btn">{esc(self.t("add_payment"))}</button></div></form>'''
        self.page(self.t("payments"),f'<h1 class="page-title">{esc(self.t("payments"))}</h1><section class="panel"><h2>{esc(self.t("add_payment"))}</h2>{form}<div class="notice">چک تا زمان وصول، پرداخت قطعی محسوب نمی‌شود و مانده بدهی را کاهش نمی‌دهد.</div></section><section class="panel"><h2>دفتر دریافت‌ها</h2><div class="table-wrap"><table><tr><th>{esc(self.t("date"))}</th><th>{esc(self.t("invoice_no"))}</th><th>{esc(self.t("customer"))}</th><th>{esc(self.t("method"))}</th><th>{esc(self.t("amount"))}</th><th>{esc(self.t("status"))}</th><th>{esc(self.t("reference"))}</th></tr>{table}</table></div></section>',"/payments")
    def checks(self):
        lang=self.session().get("lang","fa"); rows=query_all("SELECT ch.*,p.amount,p.invoice_id,i.invoice_no,c.name customer FROM checks ch JOIN payments p ON p.id=ch.payment_id JOIN invoices i ON i.id=p.invoice_id JOIN orders o ON o.id=i.order_id JOIN customers c ON c.id=o.customer_id ORDER BY ch.id DESC")
        table="".join(f'<tr><td>{esc(r["check_no"])}</td><td>{esc(r["bank"])}</td><td>{esc(r["due_date"])}</td><td>{esc(r["customer"])}</td><td>{esc(r["invoice_no"])}</td><td>{money(r["amount"],lang)}</td><td><span class="pill {"green" if r["status"]=="cleared" else "red" if r["status"]=="bounced" else "gold"}">{esc(self.t(r["status"]))}</span></td><td><div class="actions">{f'<form method="post" action="/checks/{r["id"]}/clear">{self.csrf_field()}<button class="btn small">{esc(self.t("clear_check"))}</button></form><form method="post" action="/checks/{r["id"]}/bounce">{self.csrf_field()}<button class="btn red small">{esc(self.t("bounce_check"))}</button></form>' if r["status"]=="pending" else "—"}</div></td></tr>' for r in rows) or f'<tr><td colspan="8" class="empty">{esc(self.t("no_data"))}</td></tr>'
        self.page(self.t("checks"),f'<h1 class="page-title">{esc(self.t("checks"))}</h1><div class="notice">ثبت وصول، مانده فاکتور را کاهش می‌دهد. ثبت برگشت، چک را از پرداخت قطعی خارج می‌کند و بدهی دوباره در مانده مشتری محاسبه می‌شود.</div><section class="panel"><div class="table-wrap"><table><tr><th>{esc(self.t("check_no"))}</th><th>{esc(self.t("bank"))}</th><th>{esc(self.t("due_date"))}</th><th>{esc(self.t("customer"))}</th><th>{esc(self.t("invoice_no"))}</th><th>{esc(self.t("amount"))}</th><th>{esc(self.t("status"))}</th><th>{esc(self.t("actions"))}</th></tr>{table}</table></div></section>',"/checks")
    def update_check(self,cid,action):
        conn=connect(); row=conn.execute("SELECT * FROM checks WHERE id=?",(cid,)).fetchone()
        if not row or row["status"]!="pending": conn.close(); self.flash("این چک در وضعیت قابل تغییر نیست.",True); self.redirect("/checks"); return
        new_status="cleared" if action=="clear" else "bounced"
        conn.execute("UPDATE checks SET status=? WHERE id=?",(new_status,cid)); conn.execute("UPDATE payments SET status=? WHERE id=?",(new_status,row["payment_id"]))
        conn.execute("INSERT INTO audit_logs(user_id,event,details,created_at) VALUES(?,?,?,?)",(self.current_user()["id"],"check_"+new_status,f"check_id={cid}",datetime.now().isoformat(timespec="seconds")))
        conn.commit(); conn.close(); self.flash(self.t("check_updated")); self.redirect("/checks")
    def reports(self):
        lang=self.session().get("lang","fa")
        today=date.today()
        query=parse_qs(urlparse(self.path).query)
        start_date=(query.get("from",[""])[0] or today.replace(day=1).isoformat())
        end_date=(query.get("to",[""])[0] or today.isoformat())
        try:
            start_obj=date.fromisoformat(start_date); end_obj=date.fromisoformat(end_date)
            if start_obj>end_obj: raise ValueError()
        except ValueError:
            start_obj=today.replace(day=1); end_obj=today
            start_date=start_obj.isoformat(); end_date=end_obj.isoformat()
            self.flash("بازه زمانی معتبر نیست؛ ماه جاری نمایش داده شد.",True)
        start_date=start_obj.isoformat(); end_date=end_obj.isoformat()

        total=query_one(
            "SELECT COALESCE(SUM(total),0) v FROM invoices WHERE substr(issued_at,1,10) BETWEEN ? AND ?",
            (start_date,end_date))["v"]
        collected=query_one(
            """SELECT COALESCE(SUM(p.amount),0) v FROM payments p
               JOIN invoices i ON i.id=p.invoice_id
               WHERE p.status='cleared' AND substr(p.paid_at,1,10) BETWEEN ? AND ?""",
            (start_date,end_date))["v"]
        billed_to_end=query_one(
            "SELECT COALESCE(SUM(total),0) v FROM invoices WHERE substr(issued_at,1,10)<=?",
            (end_date,))["v"]
        collected_to_end=query_one(
            """SELECT COALESCE(SUM(p.amount),0) v FROM payments p
               JOIN invoices i ON i.id=p.invoice_id
               WHERE p.status='cleared' AND substr(p.paid_at,1,10)<=?""",
            (end_date,))["v"]
        outstanding=max(0,billed_to_end-collected_to_end)
        stock=query_one(
            "SELECT COALESCE(SUM(r.length_m*p.unit_price),0) v FROM rolls r JOIN products p ON p.id=r.product_id WHERE r.status='available'")["v"]
        top=query_all(
            """SELECT c.name,COUNT(DISTINCT i.id) invoices,COALESCE(SUM(i.total),0) total
               FROM customers c JOIN orders o ON o.customer_id=c.id
               JOIN invoices i ON i.order_id=o.id
               WHERE substr(i.issued_at,1,10) BETWEEN ? AND ?
               GROUP BY c.id ORDER BY total DESC LIMIT 8""",
            (start_date,end_date))
        table="".join(f'<tr><td>{esc(r["name"])}</td><td>{money(r["invoices"],lang)}</td><td>{money(r["total"],lang)}</td></tr>' for r in top)
        if not table: table='<tr><td colspan="3" class="empty">در این بازه فاکتوری ثبت نشده است.</td></tr>'
        content=f'''<h1 class="page-title">{esc(self.t("reports"))}</h1>
        <div class="subtle">نمای مدیریتی نمونه — ارقام بر اساس اسناد ثبت‌شده محاسبه می‌شوند.</div>
        <section class="panel">
          <h2>بازه گزارش</h2>
          <form method="get" action="/reports" class="form-grid">
            <div class="field"><label>از تاریخ</label><input type="date" name="from" value="{esc(start_date)}" required></div>
            <div class="field"><label>تا تاریخ</label><input type="date" name="to" value="{esc(end_date)}" required></div>
            <div class="field" style="align-self:end"><button class="btn">اعمال بازه</button></div>
          </form>
          <p class="subtle">فروش و دریافت مربوط به بازه انتخابی‌اند؛ مانده مطالبات، مانده تجمعی تا پایان تاریخ گزارش است. ارزش موجودی، وضعیت فعلی موجودی نمونه است.</p>
        </section>
        <div class="grid">
          <div class="metric"><div class="label">جمع فاکتورهای دوره</div><div class="value">{money(total,lang)}</div></div>
          <div class="metric"><div class="label">دریافت وصول‌شده در دوره</div><div class="value">{money(collected,lang)}</div></div>
          <div class="metric gold"><div class="label">مانده مطالبات تا پایان دوره</div><div class="value">{money(outstanding,lang)}</div></div>
          <div class="metric"><div class="label">{esc(self.t("stock_value"))} — وضعیت فعلی</div><div class="value">{money(stock,lang)}</div></div>
        </div>
        <section class="panel"><h2>مشتریان بر اساس مبلغ فاکتور در بازه انتخابی</h2>
          <div class="table-wrap"><table><tr><th>{esc(self.t("customer"))}</th><th>تعداد فاکتور</th><th>{esc(self.t("total"))}</th></tr>{table}</table></div>
        </section>
        <section class="panel"><h2>تعریف شاخص‌ها و محدودیت داده</h2>
          <ul>
            <li>فقط دریافت‌های با وضعیت «وصول‌شده» از مطالبات کسر می‌شوند؛ چک در انتظار وصول وجه نقد نیست.</li>
            <li>جمع فاکتور دوره بر اساس تاریخ صدور فاکتور محاسبه شده است.</li>
            <li>دریافت دوره بر اساس تاریخ ثبت دریافت و وضعیت وصول‌شده محاسبه شده است.</li>
            <li>مانده مطالبات، مجموع فاکتورهای تا پایان تاریخ انتخابی منهای دریافت‌های وصول‌شده تا همان تاریخ است.</li>
            <li>ارزش موجودی فعلی یک برآورد ساده بر اساس متراژ رول آماده فروش ضرب‌در قیمت فعلی محصول است؛ بهای تمام‌شده حسابداری یا ارزش‌گذاری رسمی موجودی نیست.</li>
          </ul>
          <div class="notice">این گزارش هنوز نسخه اولیه است و گزارش تلفیقی چندشعبه‌ای، سود و زیان، بهای تمام‌شده، بدهی تأمین‌کنندگان و تحلیل هوشمند در مراحل بعدی توسعه می‌یابد.</div>
        </section>'''
        self.page(self.t("reports"),content,"/reports")
    def settings(self,method):
        user=self.current_user()
        if method=="POST":
            d=self.body_data()
            if d.get("action")=="save_config":
                allowed=set(CONFIG_DEFINITIONS)
                try:
                    conn=connect()
                    changed=0
                    for key in allowed:
                        if key not in d: continue
                        definition=CONFIG_DEFINITIONS[key]
                        raw=d[key]
                        value=(raw=="true") if definition["type"]=="boolean" else raw
                        if update_configuration(conn,key,value,user["id"]):
                            changed+=1
                    conn.commit(); conn.close()
                    self.flash("تنظیمات ذخیره شد." if changed else "تغییری برای ذخیره وجود نداشت.")
                except Exception as exc:
                    try: conn.rollback(); conn.close()
                    except Exception: pass
                    self.flash(str(exc),True)
                self.redirect("/settings"); return
            row=query_one("SELECT * FROM users WHERE id=?",(user["id"],))
            if not verify_password(d.get("current_password",""),row["password_hash"]): self.flash(self.t("wrong_current"),True)
            elif d.get("new_password","")!=d.get("confirm_password",""): self.flash(self.t("password_mismatch"),True)
            elif len(d.get("new_password",""))<10: self.flash(self.t("min_password"),True)
            else:
                conn=connect(); conn.execute("UPDATE users SET password_hash=? WHERE id=?",(hash_password(d["new_password"]),user["id"])); conn.commit(); conn.close(); self.flash(self.t("change_saved"))
            self.redirect("/settings"); return

        conn=connect()
        config=get_configuration(conn)
        audit=conn.execute("SELECT config_key,changed_at FROM sana_configuration_audit ORDER BY id DESC LIMIT 5").fetchall()
        conn.close()
        language_names={"fa":"فارسی","en":"English","ar":"العربية","zh":"中文"}
        currency_names={"TOMAN":"تومان","IRR":"ریال","USD":"دلار آمریکا","EUR":"یورو"}
        timezone_names={"Asia/Tehran":"تهران","Asia/Baku":"باکو","UTC":"UTC"}
        choice_names={"meter":"متر","roll":"رول","true":"فعال","false":"غیرفعال"}
        groups={}
        for key,definition in CONFIG_DEFINITIONS.items():
            groups.setdefault(definition["category"],[]).append((key,definition))
        sections=[]
        for category,items in groups.items():
            controls=[]
            for key,definition in items:
                value=config.get(key,definition["default"])
                if definition["type"]=="choice":
                    opts=[]
                    for option in definition["choices"]:
                        label=language_names.get(option,currency_names.get(option,timezone_names.get(option,choice_names.get(option,option))))
                        selected=" selected" if option==value else ""
                        opts.append(f'<option value="{esc(option)}"{selected}>{esc(label)}</option>')
                    control=f'<select name="{esc(key)}">{"".join(opts)}</select>'
                elif definition["type"]=="boolean":
                    control=f'<select name="{esc(key)}"><option value="true" {"selected" if value else ""}>فعال</option><option value="false" {"selected" if not value else ""}>غیرفعال</option></select>'
                else:
                    control=f'<input name="{esc(key)}" value="{esc(value)}" maxlength="{definition.get("max_length",120)}" required>'
                controls.append(f'<div class="field"><label>{esc(definition["label"])}</label>{control}<div class="subtle">{esc(definition["description"])}</div></div>')
            sections.append(f'<section class="panel"><h2>{esc(CATEGORY_LABELS.get(category,category))}</h2><div class="form-grid">{"".join(controls)}</div></section>')
        config_form=f'<form method="post" action="/settings">{self.csrf_field()}<input type="hidden" name="action" value="save_config">{"".join(sections)}<div class="form-actions"><button class="btn">ذخیره تنظیمات کسب‌وکار</button></div></form>'
        future=[
            ("ساختار سازمانی","شرکت‌ها، شعب، کارخانه‌ها، نمایندگی‌ها و محدوده مسئولیت مدیران","در نقشه راه"),
            ("ظاهر و تجربه کاربری","پوسته، رنگ، قلم، بنر، چیدمان و منوهای قابل تنظیم","در نقشه راه"),
            ("مالی و خزانه پیشرفته","حساب‌ها، بانک‌ها، چک، سیاست اعتبار، مالیات و تطبیق","در نقشه راه"),
            ("کاربران و مجوزها","نقش‌های قابل تعریف، سطح دسترسی و تأیید چندمرحله‌ای","در نقشه راه"),
            ("ارتباطات و یکپارچه‌سازی","SMS، ایمیل، درگاه، کارت‌خوان و API","در نقشه راه"),
            ("هوشمندی و اتوماسیون","سوجان، هشدارها، زمان‌بندی و قواعد خودکار","در نقشه راه"),
            ("زیرساخت و پشتیبان‌گیری","پایگاه داده پایدار، نشست، نسخه پشتیبان و بازیابی","نیازمند تکمیل فنی"),
        ]
        future_html="".join(f'<div class="feature"><b>{esc(title)}</b><p>{esc(desc)}</p><span class="pill gold">{esc(status)}</span></div>' for title,desc,status in future)
        form=f'''<form method="post" action="/settings">{self.csrf_field()}<div class="form-grid"><div class="field"><label>{esc(self.t("current_password"))}</label><input name="current_password" type="password" required autocomplete="current-password"></div><div class="field"><label>{esc(self.t("new_password"))}</label><input name="new_password" type="password" minlength="10" required autocomplete="new-password"></div><div class="field"><label>{esc(self.t("confirm_password"))}</label><input name="confirm_password" type="password" minlength="10" required autocomplete="new-password"></div></div><div class="form-actions"><button class="btn">{esc(self.t("save_password"))}</button></div></form>'''
        audit_html="".join(f'<tr><td>{esc(CATEGORY_LABELS.get(CONFIG_DEFINITIONS.get(r["config_key"],{}).get("category",""),"تنظیمات"))} — {esc(CONFIG_DEFINITIONS.get(r["config_key"],{}).get("label",r["config_key"]))}</td><td>{esc(r["changed_at"])}</td></tr>' for r in audit) or '<tr><td colspan="2">هنوز تغییری ثبت نشده است.</td></tr>'
        content=f'''<h1 class="page-title">{esc(self.t("settings"))}</h1>
        <div class="subtle">مرکز تنظیمات نسخه پایه SANA — گزینه‌های فعال از پیش‌فرض امن آغاز می‌شوند و تغییرات آن‌ها ثبت می‌شود.</div>
        <section class="panel"><h2>تنظیمات فعال این نسخه</h2>{config_form}</section>
        <section class="panel"><h2>حوزه‌های پیکربندی در معماری کامل SANA</h2><p class="subtle">این موارد در نقشه راه ثبت شده‌اند و هنوز نباید به‌عنوان قابلیت پیاده‌سازی‌شده تلقی شوند.</p><div class="feature-grid">{future_html}</div></section>
        <section class="panel"><h2>تاریخچه تغییر تنظیمات</h2><div class="table-wrap"><table><tr><th>تنظیم</th><th>زمان تغییر</th></tr>{audit_html}</table></div></section>
        <section class="panel"><h2>{esc(self.t("change_password"))}</h2>{form}</section>
        <section class="panel"><h2>اطلاعات محیط آزمایشی</h2><p>نام نمونه: <b>MATIN TEXTILE — قماش متین</b></p><p>پایگاه داده: SQLite آزمایشی؛ نشست‌ها هنوز در حافظه هستند.</p><div class="notice">این نسخه برای داده ساختگی است. پیش از استفاده واقعی باید پایگاه داده و نشست پایدار، پشتیبان‌گیری و بازیابی، مجوزهای کامل و آزمون امنیتی تکمیل شوند.</div></section>'''
        self.page(self.t("settings"),content,"/settings")



def main():
    init_db()
    print("="*64)
    print("MATIN TEXTILE | قماش متین — Integrated Demo 0.2.0")
    print(f"Open: http://127.0.0.1:{PORT}")
    print(f"Database: {DB_PATH}")
    print("Demo login: admin / MatinDemo2026!")
    print("Stop with Ctrl+C. Localhost only; not for public production.")
    print("="*64)
    server=ThreadingHTTPServer(("127.0.0.1",PORT),AppHandler)
    try: server.serve_forever()
    except KeyboardInterrupt: print("\nServer stopped.")
    finally: server.server_close()

if __name__=="__main__": main()
