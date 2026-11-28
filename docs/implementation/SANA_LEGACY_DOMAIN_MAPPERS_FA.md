# نگاشت دامنه‌ای نسخهٔ اول انتقال اطلاعات قدیمی در SANA

## دامنه
این نسخه چهار mapper واقعی اضافه می‌کند:
- customers ← sana_party با نقش customer و پروفایل مشتری
- suppliers ← sana_party با نقش supplier و پروفایل تأمین‌کننده
- factories ← sana_party با نقش factory
- products ← sana_product و در صورت وجود دسته‌بندی، sana_product_category

هر mapper از connection و transaction فراخواننده استفاده می‌کند و commit یا close نمی‌کند. اجرا باید از طریق LegacyImportRepository.import_record و batch با وضعیت running انجام شود.

## حفظ مبدأ
Migration 0016 جدول append-only به نام sana_legacy_source_snapshot را اضافه می‌کند. payload کامل JSON، SHA-256، شناسه مبدأ و batch نگهداری می‌شود تا فیلدهای فاقد معادل استاندارد از بین نروند.

## سیاست‌های بدون حدس
- سقف اعتبار مشتری به minor units تبدیل نمی‌شود؛ ارز و مقیاس legacy هنوز تأیید نشده‌اند. مقدار اصلی در snapshot محفوظ است.
- ارز تأمین‌کننده حدس زده نمی‌شود.
- واحد محصول باید در unit_code_map صریحاً نگاشت شود.
- tracking_mode محصول باید صریحاً تعیین شود.
- کارخانه به‌عنوان طرف‌حساب با نقش factory ثبت می‌شود، نه اینکه خودکار شعبه یا انبار فرض شود.
- وضعیت فعال نامفهوم باعث توقف همان رکورد می‌شود.

## نمونهٔ استفاده
    mapper = LegacyDomainMapper(
        batch_id=batch_id,
        source_system_code="matin_sqlite",
        unit_code_map={"متر": "m"},
        product_tracking_mode="roll",
    )
    record_mapper = mapper.for_table("products")
    mapping, created = import_repository.import_record(
        connection, context, batch_id=batch_id,
        source_record=legacy_record, mapper=record_mapper,
    )

این تنظیم نمونه است و نباید بدون تصویب واحد و سیاست ردیابی در کسب‌وکار اجرا شود.

## خارج از دامنه
orders، order_items، invoices، payments، checks، dye_lots و rolls در گام‌های بعدی پیاده‌سازی می‌شوند. این commit هیچ داده واقعی را منتقل نمی‌کند.
