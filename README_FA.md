# SANA | ثنا — مخزن توسعه و نمونه Matin Textile

این مخزن دو مسیر را در کنار هم نگه می‌دارد. آن‌ها را با هم اشتباه نگیرید:

## ۱. SANA Foundation — مسیر توسعه اصلی معماری و هسته‌ها

- شاخه توسعه: `sana-foundation-v1`
- پنل آزمایشی: https://sana-foundation-admin-test-fas6.onrender.com
- پایگاه داده آزمایشی: Render PostgreSQL 16 با نام `sana_foundation_test`
- مهاجرت پایگاه داده با Alembic مدیریت می‌شود.
- در زمان آخرین ثبت وضعیت، schema revision برابر `0064_fiscal_period_permissions` و سرویس Render در وضعیت Live بوده است.
- Build و اجرای مهاجرت‌ها در Render و آزمون‌های PostgreSQL در GitHub Actions انجام می‌شوند.

**مستندات مهم:**
- [وضعیت زیرساخت، پایگاه داده و استقرار SANA](docs/SANA_INFRASTRUCTURE_STATUS_FA.md)
- [خط مبنای معماری SANA](SANA_ARCHITECTURE_BASELINE_FA.md)
- [نگاشت مدل داده واقعی سه هسته پایه](docs/SANA_CORE_CANONICAL_DATA_MAPPING_FA.md)
- [ثبت سناریوها و نیازمندی‌ها](docs/SANA_SCENARIO_REGISTER_FA.md)
- [معماری هسته حسابداری جامع](docs/UNIVERSAL_ACCOUNTING_CORE_ARCHITECTURE_FA.md)

برای توسعه جدید، migration افزایشی Alembic و آزمون متناظر اضافه کنید؛ schema را با ایجاد جدول‌های موازی یا تغییر دستی دیتابیس دور نزنید.

## ۲. Matin Textile — نمونه قدیمی فروشگاه

فایل‌های `app.py`، `portal.py` و `gateway.py` مسیر نمونه قدیمی فروشگاه هستند. این مسیر از مسیر SANA Foundation جداست و سرویس‌های قدیمی Render نیز جداگانه نگهداری می‌شوند.

- `/` صفحه ورودی نمونه قدیمی
- `/shop/` پرتال مشتری نمونه قدیمی
- `/manage/` پنل مدیریت نمونه قدیمی
- `/healthz` بررسی سلامت

این نمونه قدیمی را برای ثبت اطلاعات واقعی یا مالی به‌کار نبرید؛ پیش از استفاده عملیاتی باید اتصال آن به هسته‌های SANA، پایگاه داده پایدار، نشست امن، بکاپ و آزمون کامل انجام شود.

## ۳. قواعد استقرار و ایمنی

- اسرار و مقادیر اتصال مانند `SANA_DATABASE_URL` و کلیدهای پیامک فقط در Environment Variables/Secret Store نگهداری شوند؛ هرگز در Git ثبت نشوند.
- محیط فعلی SANA Foundation آزمایشی و روی پلن Free است؛ برای داده عملیاتی مناسب نیست.
- سرویس آزمایشی SANA در حال حاضر Auto Deploy خاموش دارد؛ استقرار پس از CI موفق و بازبینی به‌صورت دستی انجام می‌شود.
- قبل از هر تغییر مخرب یا مهاجرت داده در محیط عملیاتی، backup/export و آزمون بازیابی لازم است.
- جزئیات واقعی سرویس، شناسه منبع دیتابیس، revision و نتیجه آزمون‌ها در [سند وضعیت زیرساخت](docs/SANA_INFRASTRUCTURE_STATUS_FA.md) ثبت می‌شود.
