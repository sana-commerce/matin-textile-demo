# نگاشت مدل داده واقعی SANA به سه هسته پایه — نسخه ۰٫۱

این سند از مدل‌های SQLAlchemy شاخه `sana-foundation-v1` استخراج شده است. هدف، جلوگیری از ساخت مدل موازی و تبدیل معماری مفهومی به نقشه مهاجرت سازگار با سامانه موجود است.

## وضعیت فیزیکی فعلی
- PostgreSQL 16، SQLAlchemy و Alembic
- جدول‌های دامنه‌ای عمدتاً در schema عمومی `public`
- revision مستقرشده: `0064_fiscal_period_permissions`
- معماری فعلی یک Modular Monolith مبتنی بر یک پایگاه داده مشترک است.
- schemaهای فیزیکی جداگانه `identity`، `party` و `catalog` هنوز ایجاد نشده‌اند.

**تصمیم:** ERD مفهومی سه هسته را نباید به‌صورت جدول‌های موازی روی دیتابیس موجود ساخت. ابتدا نگاشت و مالکیت داده تثبیت می‌شود؛ هر جداسازی با migration افزایشی و حفظ سازگاری مصرف‌کننده‌ها انجام می‌شود.

## ۱. Identity & Access Core

| مفهوم | جدول واقعی | وضعیت |
|---|---|---|
| حساب کاربری | `users` | موجود |
| پروفایل مرتبط با حساب | `people` از طریق `users.person_id` | موجود، وابستگی ۱:۱ |
| عضویت سازمانی | `memberships` | موجود |
| نقش و مجوز | `roles`, `permissions`, `role_permissions` | موجود |
| نشست | `user_sessions` | موجود |
| تلاش ورود و وضعیت امنیتی | `login_attempts`, `user_security_states` | موجود |
| ممیزی | `audit_events` | موجود |

**شکاف‌ها:** Identity مستقل از Party، نگاشت چندبه‌چند Identity-to-Party، چندنوع Credential، MFA/Passkey/Recovery و دستگاه‌های ثبت‌شده کامل نیستند. الگوریتم هش فعلی در `sana_core/security.py` از PBKDF2-HMAC-SHA256 استفاده می‌کند؛ هر مهاجرت به الگوریتم جدید باید تدریجی و سازگار با هش‌های قبلی باشد.

## ۲. Party & Organization Core

| مفهوم | جدول واقعی | وضعیت |
|---|---|---|
| شخص/طرف تجاری پایه | `people` | ساده‌شده |
| سازمان | `organizations` | موجود |
| شعبه | `branches` | موجود |
| رابطه مشتری | `customer_accounts` | موجود |
| رابطه تأمین‌کننده | `supplier_accounts` | موجود |
| طرف حساب شخص ثالث | `third_party_payee_accounts` | موجود |

**شکاف‌ها:** `people` فیلدهای شخص حقیقی/حقوقی، نام، شناسه ملی/ثبت و تماس را در یک جدول جمع کرده است. subtypeهای حقیقی/حقوقی، شناسه‌های چندگانه، روابط Party، نمایندگان و آدرس‌های چندگانه کامل نیستند. مشتری و تأمین‌کننده به `people.id` متصل‌اند. مفهوم Business از Organization جدا نشده و جدول رابطه چندبه‌چند Business–Organization وجود ندارد.

## ۳. Product & Catalog Core

| مفهوم | جدول واقعی | وضعیت |
|---|---|---|
| SKU/قلم قابل فروش یا مصرف | `stock_items` | موجود |
| قیمت‌نامه | `price_lists`, `price_list_items` | موجود |
| لات/رول | `inventory_lots` | موجود |
| محل انبار | `stock_locations` | موجود |
| گردش و رزرو موجودی | `inventory_movements`, `inventory_reservations` | موجود |
| ردیف سفارش و فاکتور | `sales_order_lines`, `sales_invoice_lines` | موجود |

**شکاف‌ها:** `stock_items` هم هویت SKU و هم قلم عملیاتی انبار را نمایندگی می‌کند. Product مستقل، Variant، Attribute/Option، Category/Catalog، رسانه و توضیحات چندزبانه و فرهنگ واحدهای اندازه‌گیری عمومی هنوز کامل نیستند. قیمت‌گذاری در PriceList جداست و باید جدا بماند؛ لات/رول و مقدار فیزیکی نیز متعلق به Inventory است.

## ۴. مرز مالکیت موتورهای عملیاتی

| حوزه | جداول اصلی |
|---|---|
| حسابداری | `ledger_accounts`, `journal_entries`, `journal_lines` |
| خزانه و چک | `treasury_checks`, `treasury_check_events`, `treasury_check_allocations` |
| تطبیق بانکی | `bank_statements`, `bank_matches`, `bank_reconciliation_*` |
| دوره مالی | `fiscal_calendars`, `fiscal_periods`, `period_close_runs`, `period_reopen_events` |
| فروش | `sales_orders`, `sales_invoices`, `customer_receipts`, `sales_returns` |
| خرید | `purchase_orders`, `supplier_bills`, `supplier_payments`, `supplier_returns` |
| انبار | `stock_locations`, `inventory_lots`, `inventory_movements`, `inventory_transfers` |
| تولید | `production_orders`, `production_operations`, `production_material_requirements`, `production_subcontractor_*` |

## ۵. مسیر مهاجرت اجرایی

### A — تثبیت وضعیت موجود
- استخراج کامل ستون‌ها، FKها، قیود یکتا، شاخص‌ها و چرخه عمر همه مدل‌ها.
- شناسایی تمام سرویس‌ها و routeهایی که `Person`، `Organization` و `StockItem` را می‌خوانند/می‌نویسند.
- افزودن characterization tests برای ثبت رفتار فعلی و جلوگیری از شکستن workflowها.

### B — Party Core
- تعریف Party مرجع و subtypeهای حقیقی/حقوقی و شناسه‌ها.
- طراحی backfill از `people` به Party با حفظ IDهای مرجع.
- حفظ APIهای قدیمی از طریق compatibility layer تا انتقال تدریجی مصرف‌کننده‌ها.
- انتقال CustomerAccount، SupplierAccount و پیمانکار به Party مرجع پس از آزمون سازگاری.

### C — Business/Organization
- تعریف Business و رابطه نوع‌دار Business–Organization.
- نگاشت Organizationهای فعلی به Businessهای اولیه بدون تغییر scope عملیاتی فعلی.
- عدم فرض برابری deployment، organization و business.

### D — Product/Catalog
- معرفی Product مرجع و Business Product Link.
- اتصال `stock_items` به Product به‌عنوان SKU/واحد عملیاتی.
- انتقال تدریجی قیمت‌نامه، سفارش، خرید، تولید و موجودی به ارجاع Product/Variant؛ حفظ ارجاع‌های قدیمی تا پایان مهاجرت.

## ۶. معیار پذیرش Migration

هر migration باید روی PostgreSQL 16 اجرا شود، تعداد و کلیدهای داده قبلی را حفظ کند، آزمون واحد و یکپارچگی مصرف‌کننده‌ها را بگذراند، rollback/forward-recovery مستند داشته باشد و پس از استقرار با revision واقعی دیتابیس و `/healthz` تأیید شود.

**نتیجه اجرایی:** این نگاشت مبنای Migration 0065 خواهد بود. تا پیش از تکمیل characterization tests و بررسی مصرف‌کننده‌ها، حذف یا جابه‌جایی جدول‌های فعلی مجاز نیست.
