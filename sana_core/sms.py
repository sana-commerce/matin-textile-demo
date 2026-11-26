"""Minimal SMS.ir Verify client for transactional one-time codes."""
from __future__ import annotations

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class SmsDeliveryError(RuntimeError):
    pass


def normalize_iran_mobile(value: str) -> str:
    digits = re.sub(r"[^0-9]", "", value or "")
    if digits.startswith("0098"):
        digits = digits[2:]
    if digits.startswith("98") and len(digits) == 12:
        return digits
    if digits.startswith("0") and len(digits) == 11:
        return "98" + digits[1:]
    raise SmsDeliveryError("شماره همراه ایران معتبر نیست.")


def send_verification_code(
    *, api_key: str, mobile: str, template_id: int,
    parameter_name: str, value: str, timeout: int = 10,
) -> str:
    """Send one named template parameter; never place credentials or codes in URLs."""
    if not api_key or not template_id:
        raise SmsDeliveryError("تنظیمات اتصال SMS.ir کامل نیست.")
    if not parameter_name or len(parameter_name) > 40:
        raise SmsDeliveryError("نام پارامتر قالب پیامک معتبر نیست.")
    if not value or len(value) > 25:
        raise SmsDeliveryError("مقدار کد پیامک باید حداکثر ۲۵ نویسه باشد.")
    recipient = normalize_iran_mobile(mobile)
    payload = {
        "mobile": recipient,
        "templateId": int(template_id),
        "parameters": [{"name": parameter_name, "value": value}],
    }
    request = Request(
        "https://api.sms.ir/v1/send/verify",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "X-API-KEY": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=max(3, min(30, int(timeout)))) as response:
            raw = response.read(65536)
    except HTTPError as exc:
        raise SmsDeliveryError(f"درگاه پیامک پاسخ HTTP {exc.code} داد.") from None
    except (URLError, TimeoutError, OSError):
        raise SmsDeliveryError("ارتباط با درگاه پیامک برقرار نشد.") from None
    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SmsDeliveryError("پاسخ درگاه پیامک قابل خواندن نیست.") from None
    if not isinstance(result, dict) or result.get("status") != 1:
        raise SmsDeliveryError("درگاه پیامک ارسال کد را تأیید نکرد.")
    data = result.get("data") or {}
    message_id = data.get("messageId")
    if message_id is None:
        raise SmsDeliveryError("شناسه پیامک در پاسخ درگاه وجود ندارد.")
    return str(message_id)
