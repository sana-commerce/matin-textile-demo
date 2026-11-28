# راه‌اندازی اتصال PostgreSQL موتور حسابداری SANA

## وضعیت معماری فعلی

موتور حسابداری SANA از PostgreSQL استفاده می‌کند. نمونهٔ قدیمی Matin Textile در حال حاضر برای رابط فروشگاهی و مدیریت از SQLite استفاده می‌کند؛ این دو هنوز به یک پایگاه دادهٔ عملیاتی مشترک مهاجرت نکرده‌اند. بنابراین این اتصال، زیرساخت موتور حسابداری را آماده می‌کند و به‌معنای آماده‌بودن سامانه برای ثبت اطلاعات واقعی یا استقرار عملیاتی نیست.

## پیش‌نیاز

- PostgreSQL نسخهٔ 16 یا بالاتر
- نصب وابستگی‌ها:

```bash
python -m pip install -r requirements.txt
```

## تنظیم متغیرهای محیطی

برای محیط محلی:

```bash
SANA_DATABASE_URL=postgresql://USER:PASSWORD@localhost:5432/sana
```

در محیط میزبانی‌شده، علاوه بر نشانی اتصال، TLS اجباری است:

```bash
SANA_DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DATABASE
SANA_DATABASE_SSLMODE=require
```

می‌توان به‌جای `SANA_DATABASE_URL` از `DATABASE_URL` استفاده کرد. مقدار اتصال نباید در کد، فایل مخزن، گزارش‌ها یا پیام خطا ثبت شود.

## اجرای migrationها

Migrationها عمداً هنگام بازشدن اتصال به‌صورت خودکار اجرا نمی‌شوند. پس از تهیهٔ نسخهٔ پشتیبان و انتخاب پایگاه دادهٔ درست، فایل‌ها را به‌ترتیب شماره اجرا کنید:

```bash
for migration in migrations/postgresql/000*.sql migrations/postgresql/001*.sql; do
  psql "$SANA_DATABASE_URL" -v ON_ERROR_STOP=1 -f "$migration"
done
```

در PowerShell ویندوز:

```powershell
Get-ChildItem migrations/postgresql/*.sql | Sort-Object Name | ForEach-Object {
    psql $env:SANA_DATABASE_URL -v ON_ERROR_STOP=1 -f $_.FullName
    if ($LASTEXITCODE -ne 0) { throw "Migration failed: $($_.Name)" }
}
```

## استفاده در سرویس‌ها

```python
from sana_accounting import PartyStatementService, connection_factory

statement_service = PartyStatementService(connection_factory)
```

هر سرویس مالک اتصال خودش است، مگر آنکه اتصال مشترک را صریحاً به متد دریافت‌کنندهٔ اتصال بدهید. اطلاعات اتصال و رمز عبور نباید در خروجی یا گزارش‌ها چاپ شوند.

## هشدار انتشار

- این تنظیمات، اتصال PostgreSQL موتور حسابداری را آماده می‌کند؛ هنوز اتصال فروش، انبار، سفارش‌ها و پنل مدیریت به یک مخزن دادهٔ عملیاتی یکپارچه تکمیل نشده است.
- از اطلاعات واقعی مشتریان یا عملیات مالی در نمونهٔ فعلی استفاده نکنید.
- پیش از استقرار واقعی باید پیکربندی secrets، بکاپ و بازیابی، مدیریت نشست پایدار، کنترل دسترسی API و آزمون بازیابی خطا تکمیل شوند.
