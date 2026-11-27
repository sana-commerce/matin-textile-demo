# وضعیت زیرساخت و استقرار SANA — ۱۴۰۵/۰۹/۰۶

این سند وضعیت مشاهده‌شده و آزموده‌شده محیط آزمایشی SANA را ثبت می‌کند. مقادیر محرمانه اتصال و رمزها عمداً در مخزن ثبت نمی‌شوند.

## ۱. مخزن و شاخه توسعه

- مخزن: `mohammadazimipishklou-arch/matin-textile-demo`
- شاخه توسعه SANA: `sana-foundation-v1`
- آخرین commit مستقرشده در این بازبینی: `4ee90fe5823406155c9b015ebf87b5accf615072`
- commit message: `Persist reopen approval event before transitioning the fiscal period`
- شاخه `main` و سرویس‌های قدیمی Matin Textile در این استقرار تغییر داده نشدند.

## ۲. سرویس آزمایشی Render

- نام: `sana-foundation-admin-test-fas6`
- Service ID: `srv-dc4c9jl9el5s73asbn90`
- URL: https://sana-foundation-admin-test-fas6.onrender.com
- منطقه: Oregon
- پلن: Free
- شاخه متصل: `sana-foundation-v1`
- Auto Deploy: خاموش؛ استقرارها فعلاً دستی و کنترل‌شده انجام می‌شوند.
- Build command: `python -m pip install -r requirements-server.txt`
- Start command: `alembic upgrade head && gunicorn sana_admin_wsgi:application --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120`
- Health check: `/healthz`

## ۳. پایگاه داده آزمایشی Render

- نام منبع: `sana-foundation-db-test-fas6`
- Postgres resource ID: `dpg-dc4c95l9el5s73asa9a0-a`
- Database name: `sana_foundation_test`
- Database user: `sana_foundation_test_user`
- PostgreSQL: نسخه اصلی 16؛ نسخه سرور مشاهده‌شده 16.16
- منطقه: Oregon، هم‌منطقه با سرویس وب
- پلن: Free
- وضعیت منبع هنگام بازبینی: available
- تاریخ انقضای فعلی منبع آزمایشی Free: 2026-12-26

برنامه از متغیر محیطی `SANA_DATABASE_URL` برای اتصال استفاده می‌کند. مقدار واقعی URL، رمز و سایر اسرار نباید در Git ثبت شوند. برای سرویس Render در همان منطقه، اتصال داخلی Render بر اتصال عمومی ترجیح دارد.

## ۴. مهاجرت پایگاه داده انجام‌شده

پیش از استقرار، نسخه ثبت‌شده دیتابیس `0044_membership_contacts` بود. کد شاخه توسعه تا revision `0064_fiscal_period_permissions` پیش رفته بود.

در استقرار کنترل‌شده مورخ 2026-11-27:
- دستور Alembic از revision 0044 تا revision 0064 اجرا شد.
- لاگ Render اجرای موفق مهاجرت‌های 0045 تا 0064 را ثبت کرد.
- پس از استقرار، مقدار `alembic_version.version_num` مستقیماً از PostgreSQL خوانده شد و `0064_fiscal_period_permissions` بود.
- شمار رکوردهای پایه پس از مهاجرت حفظ شد: یک سازمان، یک کاربر و یک شخص.
- شمار اسناد حسابداری، سفارش فروش، موجودی کالا و چک‌های خزانه در زمان بازبینی صفر بود.
- migration 0063 یک تقویم مالی پیش‌فرض برای سازمان موجود ایجاد کرده بود.

مهاجرت‌ها از طریق فرمان شروع سرویس اجرا شدند؛ هیچ جدول یا داده موجود به‌صورت دستی حذف نشد.

## ۵. آزمون و سلامت استقرار

- GitHub Actions workflow: `SANA foundation tests`
- آخرین اجرای بررسی‌شده: Run #903
- نتیجه Job: موفق
- این workflow آزمون‌های Python، زنجیره کامل Alembic روی PostgreSQL 16، آزمون‌های یکپارچگی منتخب و rollback زنجیره مهاجرت را اجرا می‌کند.
- Render Deploy ID: `dep-dc4t5hp5efls73akul00`
- نتیجه استقرار Render: `live` / `succeeded`
- Gunicorn با موفقیت شروع شد.
- درخواست Render به `GET /healthz` پاسخ HTTP 200 دریافت کرد.

این شواهد، سلامت استقرار آزمایشی و اجرای migrationها را تأیید می‌کند؛ اما به‌تنهایی تأیید انتشار عملیاتی، آزمون کامل رابط کاربری، آزمون بار یا بازبینی امنیتی مستقل نیست.

## ۶. دامنه قابلیت‌های افزوده‌شده تا revision 0064

مهاجرت‌های 0045 تا 0064 شامل موارد زیر هستند:
- تعهدات و پرداخت‌های اشخاص ثالث و اتصال پرداخت به چک صادره؛
- کنترل یکپارچگی ردیف‌های سند حسابداری، سازمان، شعبه و ارز حساب؛
- جلوگیری از تغییر ناسازگار ارز و سلسله‌مراتب حساب‌ها؛
- انتقال و تأیید چک دریافتی به تأمین‌کننده؛
- تطبیق چندبه‌چند صورت‌حساب بانکی با رویداد خزانه و ردیف دفترکل؛
- ورود کنترل‌شده صورت‌حساب بانکی و ثبت تعدیلات با کنترل دوگانه؛
- snapshot تطبیق بانکی؛
- تقویم و دوره مالی، کنترل ثبت سند در دوره، بستن و بازگشایی کنترل‌شده و مجوزهای مربوط.

## ۷. قواعد ایمنی و ادامه کار

1. این محیط صرفاً آزمایشی است؛ داده واقعی مشتریان یا اطلاعات مالی حساس نباید بدون برنامه پشتیبان‌گیری و کنترل دسترسی وارد آن شود.
2. سرویس‌های قدیمی `matin-textile-demo` و `matin-textile-demo-1` از این استقرار جدا هستند و نباید بدون بررسی مستقل تغییر کنند.
3. پیش از هر migration تغییردهنده داده در محیط عملیاتی، باید backup/export و برنامه بازیابی معتبر تهیه و آزمون شود.
4. مقدارهای secret مانند `SANA_DATABASE_URL`، کلید SMS.ir، کلید نشست و رمزها فقط در Environment Variables/Secret Store نگهداری می‌شوند.
5. تا زمان تصمیم برای محیط پایدار، انقضای منبع Free در 2026-12-26 باید در برنامه استقرار لحاظ شود.
6. Auto Deploy فعلاً خاموش می‌ماند تا تغییرات پس از موفقیت CI و بازبینی، به‌صورت کنترل‌شده مستقر شوند.

## ۸. مرجع وضعیت

این سند یک snapshot از وضعیت مشاهده‌شده در زمان بازبینی است. هر استقرار یا migration بعدی باید با commit، deploy ID، revision دیتابیس، نتیجه CI و نتیجه health check به‌روزرسانی شود.
