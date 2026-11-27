# ممیزی نقاط ثبت قطعی و اتصال به دوره مالی در SANA

## ۱. هدف

این ممیزی پیش از افزودن مدل FiscalPeriod تهیه شده تا هیچ مسیر ثبت دفترکل از کنترل دوره جا نماند. در وضعیت فعلی مدل مستقل دوره مالی و ستون دوره روی JournalEntry وجود ندارد؛ بنابراین هنوز نباید ادعا شود ثبت در دوره بسته در همه موتورهای مالی مسدود است.

## ۲. مسیرهای ثبت قطعی کشف‌شده

### دفترکل و خزانه
- `sana_core/finance.py::post_journal_entry` — تغییر سند draft به posted.
- `sana_core/finance.py::post_treasury_event_journal` — ساخت مستقیم JournalEntry با وضعیت posted برای رویداد چک.
- `sana_core/treasury.py::post_journal_entry` — مسیر مستقل ساخت سند posted با ردیف‌های دفترکل.
- `sana_core/treasury.py::transition_issued_check` — ثبت تسویه چک پرداختی تأمین‌کننده و شخص ثالث در رخداد وصول بانکی.
- `sana_core/treasury.py::acknowledge_supplier_check_transfer` — ثبت سند تسویه بدهی با واگذاری چک دریافتی به تأمین‌کننده.
- `sana_core/treasury.py::record_supplier_check_transfer_bounce` — سند معکوس برگشت چک واگذارشده.

### خرید و پرداختنی
- `sana_core/payables.py::post_supplier_bill` — قطعی‌سازی فاکتور خرید و سند دفترکل.
- `sana_core/payables.py::pay_supplier_bills` — ثبت سند پرداخت چند فاکتور.
- `sana_core/payables.py::post_supplier_credit_note` — ثبت سند بستانکاری/اصلاح فاکتور خرید.
- `sana_core/purchasing.py::post_supplier_return` — سند برگشت خرید و در صورت نیاز برگشت بهای تمام‌شده.
- `sana_core/purchasing.py::allocate_purchase_landed_cost` — ثبت مستقیم سند تخصیص هزینه حمل/خرید به موجودی.

### بدهی‌های اشخاص ثالث
- `sana_core/third_party_payables.py::post_third_party_obligation` — قطعی‌سازی بدهی مستقل شخص ثالث.
- `sana_core/third_party_payables.py::pay_third_party_obligations` — ثبت پرداخت نقدی/بانکی چند تعهد.

### فروش و دریافتنی
- `sana_core/sales.py::post_sales_invoice_journal` — قطعی‌سازی فاکتور فروش.
- `sana_core/sales.py::allocate_customer_receipt` — ثبت سند تخصیص دریافت مشتری به فاکتور.
- `sana_core/sales.py::complete_sales_return_inspection` — ثبت سند برگشت فروش/اعتبار.

### مغایرت بانکی
- `sana_core/bank_reconciliation.py::approve_bank_reconciliation_adjustment` — ثبت سند اصلاح بانکی پس از تأیید مجاز.
- `sana_core/bank_reconciliation.py::reverse_bank_reconciliation_adjustment` — سند معکوس اصلاح بانکی.

## ۳. نکته فنی مهم

تمام مسیرها صرفاً یک الگوی مشترک ندارند: بعضی ابتدا سند draft می‌سازند و بعد status را posted می‌کنند؛ بعضی از ابتدا JournalEntry را با status=posted می‌سازند؛ برخی از مسیرهای خزانه، سند و تغییر وضعیت چک/پرداخت را در یک تراکنش ثبت می‌کنند. بنابراین افزودن کنترل فقط به تابع `finance.post_journal_entry` کافی نیست.

طرح هدف:
1. سرویس مرکزی `resolve_fiscal_period` با ورودی organization/legal entity، تاریخ مؤثر و scope شعبه.
2. اتصال هر JournalEntry قطعی به `fiscal_period_id` معتبر.
3. guard مشترک در لایه ORM برای پوشش همه مسیرهای ORM و guard پایگاه داده PostgreSQL برای جلوگیری از دورزدن سرویس.
4. migration backfill برای اسناد تاریخی با دوره متناظر؛ سوابق خارج از محدوده دوره‌ها باید در گزارش خطا/استثنا بمانند، نه اینکه به‌طور خودکار به دوره جاری منتقل شوند.
5. immutable بودن تاریخ/دوره/سازمان سند پس از قطعی‌سازی؛ اصلاح فقط با سند معکوس یا اصلاحی در دوره باز.
6. آزمون end-to-end برای هر مسیر فهرست‌شده، شامل ایجاد مستقیم posted، تغییر draft به posted، reversal، عملیات هم‌زمان و rollback.

## ۴. سیاست اسناد دیرهنگام و برگشتی

تاریخ مؤثر اقتصادی و زمان ثبت سامانه باید جدا باشند. اگر دوره تاریخ مؤثر بسته باشد، سرویس نباید بی‌صدا سند را به دوره دیگری منتقل کند. سیاست مجاز باید یکی از این‌ها را صریح انتخاب کند:
- درخواست بازگشایی و ثبت در دوره اصلی؛ یا
- ثبت در دوره جاری با حفظ تاریخ رویداد اصلی به‌عنوان مرجع/تاریخ سند مبدأ و افشای اختلاف دوره‌ای در گزارش.

سند معکوس باید از سیاست تاریخ دوره پیروی کند؛ تاریخ معکوس‌سازی، زمان رخداد برگشت و تاریخ سند اصلی می‌توانند متفاوت باشند و نباید در یک فیلد مبهم ادغام شوند.

## ۵. برنامه آزمون پوشش

- هر مسیر posting در بخش ۲ در دوره باز موفق شود.
- همان مسیر در دوره بسته fail کند و هیچ سند، پرداخت، وضعیت چک یا مانده‌ای نیمه‌کاره نماند.
- دو درخواست هم‌زمان برای قطعی‌سازی یک سند فقط یک ثبت بسازند.
- تغییر تاریخ/سازمان/شعبه/period_id سند قطعی رد شود.
- سند تاریخی backfill شده به دوره صحیح متصل شود.
- در نبود دوره، بیش از یک دوره منطبق، ارز/شخصیت حقوقی ناسازگار یا دوره نامعتبر، ثبت fail closed باشد.
- در PostgreSQL، trigger و قفل تراکنشی از race میان بستن دوره و ثبت سند جلوگیری کنند.
- rollback کامل migrationها و آزمون مسیرهای قدیمی پس از backfill اجرا شود.

## ۶. ترتیب اجرا

1. تثبیت مدل تقویم و دوره و سیاست محدوده سازمان/شخصیت حقوقی.
2. migration مدل و backfill امن اسناد تاریخی.
3. افزودن سرویس مرکزی و guard در همه مسیرهای فهرست‌شده.
4. افزودن کنترل snapshot و checklist بستن دوره.
5. افزودن بازگشایی کنترل‌شده و اتصال مغایرت بانکی.
6. اجرای مجموعه آزمون کامل PostgreSQL و سپس فعال‌سازی تدریجی.

این سند ممیزی دامنه و نقاط اتصال است؛ پیاده‌سازی دوره مالی تا زمان تکمیل migrationها و آزمون‌های فوق، قابلیت موجود محسوب نمی‌شود.
