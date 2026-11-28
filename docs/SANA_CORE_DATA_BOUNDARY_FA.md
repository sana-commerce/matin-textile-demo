# لایهٔ مرکزی داده و هویت SANA

## هدف
این لایه مرز مشترک عملیات دامنه‌ای سامانه است. حسابداری، فروش، سفارش، انبار، خزانه و پرتال‌ها باید به یک PostgreSQL برای هر استقرار مستقل متصل شوند؛ هر استقرار شناسهٔ کسب‌وکار خود را دارد. این ساختار، مدل SaaS چندمستاجری متمرکز نیست.

## اجزای افزوده‌شده
- `sana_core.context.BusinessContext`: زمینهٔ تغییرناپذیر هر عملیات شامل شناسهٔ کسب‌وکار، کاربر اجراکننده و شناسهٔ درخواست.
- `sana_core.database.CoreDatabase`: یک اتصال برای هر واحد کار؛ تنظیم metadata با `SET LOCAL`؛ commit در موفقیت و rollback در خطا؛ بستن اتصال در همهٔ حالت‌ها.
- Migration شمارهٔ 0011: هویت مشترک کاربر، کسب‌وکار مستقل، عضویت کاربر در کسب‌وکار، نقش/مجوز، ساختار شعب و واحدها، نشست با هش توکن، و کلیدهای خارجی اتصال ledger و party به کسب‌وکار.

## قرارداد تراکنش
```python
from sana_core import BusinessContext, CoreDatabase

context = BusinessContext(
    business_instance_id=business_id,
    actor_user_id=authenticated_user_id,
    request_id=request_id,
)
database = CoreDatabase()

with database.transaction(context) as connection:
    # همهٔ repositoryهای یک use-case باید همین connection را دریافت کنند.
    ...
```

- هر use-case چندجدولی باید یک connection مشترک و یک transaction مشترک دریافت کند.
- متدهای repository نباید خودسرانه commit یا close کنند.
- عملیات فقط‌خواندنی می‌توانند `read_only=True` باشند.
- زمینهٔ کسب‌وکار باید پس از احراز هویت و کنترل عضویت/مجوز ساخته شود؛ ورودی خام کاربر منبع معتبر business ID نیست.
- شناسهٔ کسب‌وکار و کاربر با `SET LOCAL` به همان transaction محدود می‌شوند و به درخواست بعدی نشت نمی‌کنند.
- این metadata به‌تنهایی جایگزین کنترل دسترسی نیست؛ repositoryها و سرویس‌ها باید مالکیت ledger، party، شعبه و منابع را کنترل کنند. سیاست‌های RLS سراسری در مرحلهٔ سخت‌سازی بعدی افزوده می‌شوند.

## ترتیب migration و دادهٔ موجود
Migrationهای 0001 تا 0011 باید به ترتیب روی PostgreSQL اجرا شوند. Migration 0011 در دیتابیس تازه آماده است. اگر روی دیتابیسی اجرا می‌شود که ledger یا party دارد، ابتدا برای هر رکورد `business_instance_id` یک رکورد معتبر در `sana_business_instance` ایجاد/تطبیق دهید؛ سپس constraintهای `NOT VALID` را با بررسی داده‌ها validate کنید. این migration عمداً دادهٔ SQLite نمونه را منتقل نمی‌کند و مدیر اولیه یا گذرواژهٔ پیش‌فرض ایجاد نمی‌کند.

## مرزهای فعلی
- رابط قدیمی `app.py` و `portal.py` هنوز به SQLite وابسته است و به این لایه متصل نشده است.
- هنوز endpoint عملیاتی، ورود کاربر، صدور نشست، مدیریت permission یا repositoryهای فروش/انبار ساخته نشده‌اند.
- هیچ migration در startup اجرا نمی‌شود.
- اتصال PostgreSQL از `SANA_DATABASE_URL` یا `DATABASE_URL` می‌آید؛ در میزبانی TLS اجباری است؛ fallback به SQLite وجود ندارد.
- قبل از استفادهٔ واقعی باید احراز هویت، مجوزدهی، RLS، rate limit، مدیریت secrets، backup/restore و آزمون‌های end-to-end تکمیل شوند.


## Repositoryهای مشترک
ماژول `sana_core.repositories` اکنون قراردادهای اولیهٔ دسترسی به داده را پیاده می‌کند:
- `BusinessRepository`: خواندن مشخصات استقرار کسب‌وکار از روی context.
- `AccessRepository`: الزام عضویت فعال و کنترل permission در همان transaction.
- `LedgerRepository`: دریافت و فهرست دفترهای حسابداری فقط در محدودهٔ کسب‌وکار جاری.
- `PartyRepository`: ایجاد، دریافت و جست‌وجوی اشخاص با فیلتر اجباری business scope.
- `BusinessUnitRepository`: ایجاد و فهرست شعب، انبارها، کارخانه‌ها و واحدهای سازمانی.

تمام متدها یک connection موجود را می‌گیرند؛ هیچ repository اتصال جدید نمی‌سازد، commit نمی‌کند و connection را نمی‌بندد. مالک تراکنش فقط `CoreDatabase.transaction` یا use-case فراخواننده است. بنابراین چند repository می‌توانند در یک واحد کار و تراکنش واحد استفاده شوند.

نمونه:
```python
with CoreDatabase().transaction(context) as conn:
    AccessRepository().require_permission(conn, context, "parties.create")
    party_id = PartyRepository().create(
        conn, context, party_kind="organization", display_name="نمونه"
    )
```

Permission باید در جدول `sana_permission` تعریف و به نقش مربوطه متصل شده باشد؛ نبودن permission به معنی رد دسترسی است. ساخت کاربر، نقش پیش‌فرض یا دسترسی مدیر به‌صورت ضمنی انجام نمی‌شود.
