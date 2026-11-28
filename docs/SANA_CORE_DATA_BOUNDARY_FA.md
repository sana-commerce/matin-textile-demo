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

## قرارداد تراکنش مشترک برای عملیات مالی

برای جلوگیری از commitهای جزیره‌ای، سرویس‌های زیر اکنون connection اختیاری می‌پذیرند:
- `ObligationService.create(item, connection=conn)`
- `InvoiceObligationAdapter.create_from_invoice(source, connection=conn)`
- `JournalPostingService.post(..., connection=conn)`
- `CashTransactionService.record(item, connection=conn)` (از قبل پشتیبانی می‌شد)

اگر connection به سرویس داده نشود، سرویس مالک اتصال است و commit/rollback/close را خودش انجام می‌دهد. اگر connection از طرف use-case داده شود، سرویس فقط query و mutation را اجرا می‌کند و تحت هیچ شرایطی commit، rollback یا close انجام نمی‌دهد. مالکیت تراکنش با فراخواننده باقی می‌ماند.

### گردش ثبت فاکتور قطعی

`sana_accounting.workflows.InvoiceAccountingWorkflow` یک هماهنگ‌کنندهٔ اولیه برای ثبت اثر حسابداری فاکتور است. موتور فروش یا خرید باید ابتدا snapshot معتبر فاکتور قطعی را در همان connection ذخیره/قفل کند؛ سپس workflow با همان connection:
1. تعهد دریافتنی (فروش) یا پرداختنی (خرید) را به‌صورت idempotent ایجاد می‌کند.
2. سند دوبل حسابداری را با کنترل دفتر، دورهٔ مالی، حساب‌های فعال و تراز ثبت می‌کند.
3. connection را commit نمی‌کند؛ commit نهایی فقط در `CoreDatabase.transaction` یا use-case مالک انجام می‌شود.

نمونهٔ استفاده:

```python
with CoreDatabase().transaction(context) as conn:
    # فروش/خرید باید فاکتور قطعی را با همین conn ثبت و اعتبارسنجی کند.
    obligation_id, journal_id = invoice_workflow.post_invoice(
        source=trusted_invoice_snapshot,
        fiscal_period_id=period_id,
        journal_no=next_journal_no,
        journal_date=invoice_date,
        description="ثبت فاکتور",
        lines=balanced_journal_lines,
        idempotency_key=f"invoice:{invoice_id}:posting:v1",
        connection=conn,
        created_by=context.actor_user_id,
    )
```

این workflow هنوز به جدول‌ها و مسیرهای قدیمی فروش/خرید متصل نشده است؛ عمداً snapshot ورودی را از موتور مالک سند دریافت می‌کند. تا زمان انتقال فروش/خرید به PostgreSQL و استفاده از همین transaction مشترک، نباید آن را به‌عنوان اتصال عملیاتی کامل فاکتور تلقی کرد.

## تراکنش مشترک خزانه، دریافت‌وپرداخت و تسویه

سرویس‌های زیر اکنون پارامتر اختیاری `connection` می‌پذیرند:
- `SettlementService.allocate_cash(..., connection=conn)`
- `SettlementReversalService.reverse(..., connection=conn)`
- `SettlementReversalService.reverse_and_refund(..., connection=conn)`
- `ChequeTreasuryService.receive(..., connection=conn)`
- `ChequeTreasuryService.allocate(..., connection=conn)`
- `ChequeTreasuryService.change_custody(..., connection=conn)`

قاعدهٔ مالکیت همان قرارداد هسته است: اگر اتصال بیرونی داده شود، سرویس commit/rollback/close نمی‌کند. مالک use-case باید همهٔ مراحل را در یک `CoreDatabase.transaction(context)` اجرا کند. در حالت مستقل و بدون connection، سرویس همچنان اتصال خودش را مدیریت می‌کند.

### گردش دریافت وجه و تخصیص به فاکتور

`SettlementWorkflow.record_and_allocate` دریافت/پرداخت واقعی را از طریق `CashTransactionService` با سند دوبل ثبت می‌کند و سپس همان وجه را به تعهد مشخص تخصیص می‌دهد؛ هر دو مرحله دقیقاً یک connection می‌گیرند. تخصیص می‌تواند کمتر از مبلغ وجه باشد و باقیمانده به‌عنوان پیش‌پرداخت/اعتبار تخصیص‌نیافته باقی می‌ماند. تخصیص بیش از مبلغ وجه پیش از هر نوشتنی رد می‌شود.

```python
with CoreDatabase().transaction(context) as conn:
    cash_id, journal_id, allocation_id = settlement_workflow.record_and_allocate(
        transaction=customer_receipt,
        obligation_id=invoice_obligation_id,
        allocated_minor=partial_or_full_amount,
        allocation_idempotency_key=f"settlement:{receipt_id}:{invoice_id}",
        connection=conn,
        created_by=context.actor_user_id,
    )
```

### برگشت و بازپرداخت

`reverse_and_refund(..., connection=conn)` اکنون می‌تواند در تراکنش بیرونی اجرا شود. ثبت رویداد برگشت، ثبت وجه بازپرداختی و سند حسابداری آن و پیوند ممیزی برگشت به بازپرداخت، همگی باید با یک connection مشترک و یک commit نهایی انجام شوند.

دریافت چک همچنان صرفاً ورود به خزانه/حفاظت کسب‌وکار است؛ تخصیص به بدهی یا فاکتور اختیاری و جداگانه باقی می‌ماند. چک دریافت‌شده تا وصول واقعی، وجه نقد یا تسویه‌شده محسوب نمی‌شود.
