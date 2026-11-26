# استقرار پوسته مدیریت SANA

## پیش‌نیازها
- Python 3.12
- PostgreSQL 16 یا سازگار
- دامنه/میزبان HTTPS و reverse proxy یا پلتفرم WSGI
- اجرای مهاجرت‌های Alembic پیش از شروع برنامه

## تنظیمات محیط
- `SANA_DATABASE_URL`: نشانی اتصال PostgreSQL با درایور psycopg.
- `SANA_SESSION_TTL`: عمر نشست به ثانیه؛ پیش‌فرض 43200.
- `SANA_SESSION_COOKIE`: نام کوکی؛ پیش‌فرض sana_session.
- `SANA_COOKIE_SECURE=true`: در محیط HTTPS الزامی.
- `SANA_PASSWORD_ITERATIONS`: تعداد دور PBKDF2؛ حداقل 300000 و پیش‌فرض 600000.
- `SANA_DEPLOYMENT_MODE`: cloud، hybrid یا on_premises مطابق سیاست استقرار.
- `SANA_SMSIR_API_KEY`: کلید API خصوصی SMS.ir؛ فقط در Secret/Environment میزبان ثبت شود.
- `SANA_SMSIR_RESET_TEMPLATE_ID`: شناسه عددی قالب تأییدشده برای بازیابی گذرواژه.
- `SANA_SMSIR_RESET_PARAMETER_NAME`: نام پارامتر قالب؛ پیش‌فرض `CODE` و باید دقیقاً با placeholder قالب مطابقت داشته باشد.
- `SANA_SMSIR_TIMEOUT`: مهلت درخواست به ثانیه؛ پیش‌فرض ۱۰ و بازه مجاز ۳ تا ۳۰.

## استقرار با Gunicorn
نصب وابستگی‌های سرور:

```bash
python -m pip install -r requirements-server.txt
```

اجرای مهاجرت‌ها در مرحله release/pre-deploy:

```bash
alembic upgrade head
```

اجرای برنامه:

```bash
gunicorn sana_admin_wsgi:application --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120
```

فایل `Procfile` فرمان وب را برای پلتفرم‌هایی مانند Render تعریف می‌کند. مهاجرت پایگاه داده باید در مرحله release/pre-deploy اجرا شود، نه هم‌زمان توسط هر worker.

## ایجاد مالک اولیه
پس از اجرای مهاجرت‌ها و فقط روی پایگاه داده خالی، ابزار یک‌باره زیر مالک اولیه، سازمان، شعبه و نقش مالک را می‌سازد. ابزار تمام مجوزهای ثبت‌شده در همان نسخه را به نقش مالک اعطا می‌کند؛ نقش، مالک سازمانی است و `is_superuser` پلتفرم نمی‌شود.

```bash
python sana_admin_bootstrap.py --username owner --display-name "مدیر اصلی" --organization-code MATIN --organization-name "Matin Textile" --branch-code MAIN --branch-name "شعبه مرکزی"
```

ابزار برای ادامه نیازمند واردکردن عبارت `CREATE` و واردکردن/تکرار گذرواژه از طریق ورودی مخفی است. گذرواژه در آرگومان خط فرمان، خروجی یا فایل تنظیمات قرار نمی‌گیرد. اجرای دوباره روی پایگاه داده‌ای که کاربر یا سازمان دارد عمداً رد می‌شود. ثبت‌نام عمومی مدیر فعال نشود.

## کنترل‌های پیش از انتشار
- اجرای مهاجرت‌ها و تست اتصال PostgreSQL.
- HTTPS اجباری و کوکی Secure.
- پشتیبان‌گیری و آزمون بازیابی پایگاه داده.
- محدودسازی نرخ درخواست در reverse proxy/WAF، علاوه بر محدودسازی تلاش ورود داخل برنامه.
- MFA و بازیابی گذرواژه قبل از استفاده عمومی؛ برای بازیابی پیامکی، کلید API و شناسه قالب تأییدشده SMS.ir باید در Secretهای میزبان ثبت و با شماره آزمایشی کنترل شود.
- تعریف کاربر مالک اولیه از مسیر bootstrap امن.
- بررسی سیاست دسترسی گزارش‌ها: گزارش فعلی در سطح سازمانی است؛ نقش محدود به شعبه نباید از آن استفاده کند تا فیلتر شعبه‌ای گزارش‌ها پیاده‌سازی و آزموده شود.
- بررسی جداسازی سازمان و شعبه با حساب‌های آزمایشی مستقل.


## آماده‌سازی قالب SMS.ir برای بازیابی
1. در پنل SMS.ir یک قالب از نوع ارسال سریع/Verify بسازید و placeholder با نام `#CODE#` تعریف کنید.
2. پس از تأیید قالب، شناسه عددی آن را در `SANA_SMSIR_RESET_TEMPLATE_ID` قرار دهید.
3. نام پارامتر را در `SANA_SMSIR_RESET_PARAMETER_NAME` برابر `CODE` بگذارید، مگر اینکه نام placeholder قالب متفاوت باشد.
4. کلید API را فقط در متغیر محرمانه `SANA_SMSIR_API_KEY` ثبت کنید؛ هرگز در GitHub، فایل تنظیمات یا گزارش‌ها قرار ندهید.
5. ابتدا با کلید Sandbox و قالب آزمایشی SMS.ir، ارسال و بازیابی را کنترل کنید. برای ارسال واقعی به کلید Production و قالب تأییدشده نیاز است.
