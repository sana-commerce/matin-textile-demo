# کارخانه ساخت استقرارهای مستقل SANA

**وضعیت:** ابزار تولید Blueprint پیاده‌سازی‌شده؛ ایجاد منابع واقعی فقط پس از بازبینی و تأیید هزینه انجام می‌شود.

## هدف

برای هر مشتری SANA یک Render Blueprint مستقل تولید می‌شود که دقیقاً یک Web Service و یک PostgreSQL اختصاصی می‌سازد. همه استقرارها از یک مخزن و کدبیس مشترک استفاده می‌کنند، اما نام منابع، پایگاه داده، تنظیمات، هویت Instance و داده‌ها مستقل‌اند.

این ابزار هیچ منبعی در Render ایجاد نمی‌کند و هیچ هزینه‌ای ندارد؛ فقط فایل پیکربندی تولید می‌کند.

## تولید Blueprint آزمایشی

از ریشه مخزن:

```bash
python scripts/generate_instance_blueprint.py \
  --slug samin-fashion \
  --display-name "Samin Fashion" \
  --profile retail \
  --environment demo
```

خروجی:

```text
deploy/instances/samin-fashion/render.yaml
```

پروفایل‌های فعلی:
- `retail`
- `wholesale`
- `distribution`
- `garment_manufacturing`
- `textile_manufacturing`

برای هر مشتری باید slug یکتا انتخاب شود. ابزار نام سرویس، نام پایگاه داده، کد سازمان، کد کسب‌وکار و شناسه Instance را از slug می‌سازد. فایل موجود را بازنویسی نمی‌کند.

## تولید Blueprint عملیاتی

در محیط عملیاتی، پلن‌ها باید صریح و غیررایگان باشند. ابزار عمداً پلن رایگان را برای Production رد می‌کند:

```bash
python scripts/generate_instance_blueprint.py \
  --slug samin-fashion \
  --display-name "Samin Fashion" \
  --profile retail \
  --environment production \
  --web-plan 0.5c-512mb \
  --database-plan 0.5c-1g \
  --region frankfurt
```

شناسه‌های پلن نمونه‌اند؛ پیش از سفارش نهایی باید قیمت و دسترس‌پذیری روز در داشبورد Render بررسی شود. انتخاب پلن و ایجاد منابع پولی نیازمند تصمیم صریح مالک است.

## ایجاد منابع در Render

1. فایل خروجی را در Git commit و push کنید.
2. در Render گزینه ایجاد Blueprint را باز کنید.
3. مخزن مشترک SANA را انتخاب کنید.
4. شاخه‌ای را که فایل در آن قرار دارد انتخاب کنید.
5. مسیر Blueprint را دقیقاً روی `deploy/instances/<slug>/render.yaml` بگذارید.
6. قبل از Apply، برنامه تغییرات را بررسی کنید: باید فقط یک Web Service و یک PostgreSQL با نام‌های همان Instance باشد.
7. پلن‌ها، منطقه، فضای ذخیره‌سازی، دوره نگهداری، پشتیبان‌گیری و هزینه را بررسی کنید.
8. فقط پس از تأیید مالک، Sync/Apply را اجرا کنید.

Blueprintهای مستقل را با نام و مسیر فایل مستقل بسازید؛ از نام‌گذاری تکراری منابع یا مدیریت منابع دو Instance توسط یک Blueprint مشترک خودداری کنید.

## آنچه پس از اولین Deploy رخ می‌دهد

- Render متغیر `SANA_DATABASE_URL` را از اتصال خصوصی PostgreSQL همان Blueprint تأمین می‌کند.
- دستور شروع ابتدا `alembic upgrade head` را اجرا می‌کند و سپس Gunicorn را بالا می‌آورد.
- مسیر راه‌اندازی، manifest غیرمحرمانه همان Instance را می‌خواند و Business، Organization، شعبه و رکورد `SanaInstance` را در همان DB مستقل می‌سازد.
- کد راه‌اندازی idempotent است؛ restartهای بعدی همان Instance را دوباره نمی‌سازند.
- `/healthz` برای بررسی سلامت سرویس تعریف شده است.
- auto-deploy خاموش است؛ انتشار نسخه جدید باید طبق سیاست انتشار کنترل‌شده انجام شود.

در Blueprint آزمایشی رایگان، migration در فرمان شروع و پیش از Gunicorn اجرا می‌شود و سرویس با یک worker بالا می‌آید. در Blueprint عملیاتی، چون پلن غیررایگان اجباری است، migration در `preDeployCommand` و جدا از شروع workerها اجرا می‌شود؛ فرمان start فقط Gunicorn را اجرا می‌کند. این جداسازی برای جلوگیری از اجرای هم‌زمان migration توسط چند worker/instance است. تعداد instanceها در نسخه اول یک است و افزایش ظرفیت باید همراه با آزمون بار و بررسی اتصال DB انجام شود.

## ساخت مالک اولیه

پس از Live شدن سرویس و اطمینان از migrationها، مالک اولیه باید با ابزار امن زیر ساخته شود:

```bash
python sana_admin_bootstrap.py \
  --username owner \
  --display-name "مدیر اصلی" \
  --organization-code ORG_SAMIN_FASHION \
  --organization-name "Samin Fashion" \
  --branch-code MAIN \
  --branch-name "شعبه مرکزی"
```

این دستور باید در محیطی اجرا شود که `SANA_DATABASE_URL` به پایگاه همان Instance اشاره کند. گذرواژه در ورودی مخفی درخواست می‌شود؛ آن را در آرگومان، Git، فایل قابل commit یا گفت‌وگو قرار ندهید. ابزار فقط پایگاه داده خالی را می‌پذیرد و اجرای دوباره روی DB دارای کاربر/سازمان را رد می‌کند.

بعد از ایجاد مالک، ورود از مسیر `/manage/login` انجام می‌شود. اولین ورود مدیر، هویت canonical و عضویت/نقش را از مسیر موجود bootstrap می‌کند.

## مرزهای ایمنی و موارد خارج از دامنه فعلی

- ابزار فعلی زیرساخت را به‌صورت خودکار Apply نمی‌کند؛ تولید فایل و ایجاد منابع دو مرحله جدا هستند.
- دامنه اختصاصی، DNS، فضای ذخیره‌سازی فایل/Object Storage، SMS.ir، درگاه پرداخت، بکاپ سفارشی، MFA و پایش باید جداگانه تنظیم و آزموده شوند.
- Blueprint به‌تنهایی تأیید نمی‌کند که اطلاعات مشتری واقعی، محتوای آموزشی، لوگو و قالب‌ها آماده‌اند.
- پلن رایگان فقط برای آزمون کوتاه‌مدت و داده مصنوعی است؛ برای Production مناسب نیست.
- برای مشتری On-Premises یا Customer Cloud، همین کدبیس و manifest حفظ می‌شود اما adapter استقرار متناسب با زیرساخت مشتری لازم است.
- هر پایگاه داده دقیقاً یک Instance دارد؛ تبادل میان مشتریان فقط از شبکه فدره و Gateway مجاز SANA انجام می‌شود، نه از طریق اتصال مستقیم به DB شریک.
