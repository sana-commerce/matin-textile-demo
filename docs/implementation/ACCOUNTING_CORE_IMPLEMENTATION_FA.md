# پیاده‌سازی هسته حسابداری SANA — نسخه ۱.۱

**شاخه:** `sana-accounting-core-v1`  
**وضعیت:** مهاجرت پایه، سرویس ثبت سند و آزمون‌های اعتبارسنجی اولیه در مخزن ثبت شده‌اند؛ اجرای واقعی PostgreSQL هنوز باید در محیط دارای پایگاه داده انجام شود.

## آنچه اکنون به کد تبدیل شده است

- بسته Python مستقل `sana_accounting` برای هسته حسابداری.
- `JournalPostingService` با تراکنش اتمیک، کنترل دفتر و دوره باز، کنترل تاریخ سند، کنترل تعلق و فعال‌بودن حساب‌ها، کلید idempotency و ثبت دوطرفه.
- مبالغ فقط integer در کوچک‌ترین واحد پولی هستند؛ float رد می‌شود.
- مهاجرت `0002_accounting_integrity.sql` برای کنترل تراز سند ثبت‌شده و جلوگیری از حذف/ویرایش سطرهای اسناد ثبت‌شده.
- آزمون‌های واحد برای سند متوازن، نامتوازن، ردیف نامعتبر و مبلغ اعشاری.

## قرارداد اتصال

سرویس به یک connection factory سازگار با Python DB-API نیاز دارد؛ برای PostgreSQL می‌توان از `psycopg` استفاده کرد. وابستگی عمداً در این مرحله به برنامه نمونه Matin تحمیل نشده است.

نمونه استفاده:

```python
import psycopg
from datetime import date
from sana_accounting import JournalLine, JournalPostingService

service = JournalPostingService(lambda: psycopg.connect(DATABASE_URL))
journal_id = service.post(
    ledger_id=ledger_id,
    fiscal_period_id=period_id,
    journal_no=1001,
    journal_date=date(2026, 11, 28),
    source_module="manual",
    description="ثبت افتتاحیه نمونه",
    idempotency_key="opening-demo-1001",
    lines=[
        JournalLine(account_id=cash_account, currency="IRR", debit_minor=500000,
                    base_debit_minor=500000),
        JournalLine(account_id=capital_account, currency="IRR", credit_minor=500000,
                    base_credit_minor=500000),
    ],
)
```

## اجرای آزمون‌های واحد

```bash
python -m unittest discover -s tests -v
```

این آزمون‌ها مستقل از PostgreSQL هستند و قواعد پایه ورودی را بررسی می‌کنند. آزمون تراکنش واقعی، قفل هم‌زمانی، triggerها و مهاجرت‌ها باید در CI دارای PostgreSQL اضافه شود.

## موارد باقی‌مانده پیش از عملیاتی‌شدن

1. اجرای migrationهای 0001 و 0002 روی PostgreSQL واقعی و رفع خطاهای نسخه/محیط.
2. افزودن تست یکپارچگی PostgreSQL برای idempotency هم‌زمان، دوره بسته، حساب نامعتبر، trigger تراز و immutability.
3. ساخت سرویس معکوس‌سازی سند و گردش اصلاحی با پیوند به سند اصلی.
4. تکمیل تخصیص دریافت/پرداخت، دفتر چک مستقل و کنترل مجموع تخصیص‌ها در سطح تراکنش.
5. افزودن مهاجرت هویت/اشخاص/شعب و کلیدهای خارجی واقعی.
6. تعریف chart of accounts و بسته‌های حسابداری متناسب با کشور/صنعت و سیاست چندارزی.
7. افزودن CI و اتصال امن از طریق متغیر محیطی؛ هیچ رمز یا نشانی اتصال نباید در مخزن ثبت شود.

**محدودیت مهم:** این کد هسته اولیه قابل توسعه است، نه حسابداری آماده بهره‌برداری یا مشاوره مالیاتی/استانداردهای محلی.
