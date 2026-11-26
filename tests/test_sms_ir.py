import io
import json
from unittest.mock import patch

import pytest

from sana_core.sms import SmsDeliveryError, normalize_iran_mobile, send_verification_code


def test_normalize_iran_mobile_formats():
    assert normalize_iran_mobile("0912-345-6789") == "989123456789"
    assert normalize_iran_mobile("+989123456789") == "989123456789"
    assert normalize_iran_mobile("00989123456789") == "989123456789"


def test_sms_ir_verify_uses_api_key_header_and_named_template_parameter():
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, size):
            return json.dumps({"status": 1, "data": {"messageId": 12345}}).encode()
    with patch("sana_core.sms.urlopen", return_value=Response()) as mocked:
        result = send_verification_code(
            api_key="secret-test-key", mobile="09123456789",
            template_id=123456, parameter_name="CODE", value="12345678",
        )
    request = mocked.call_args.args[0]
    assert request.full_url == "https://api.sms.ir/v1/send/verify"
    assert request.get_header("X-api-key") == "secret-test-key"
    payload = json.loads(request.data.decode())
    assert payload["mobile"] == "989123456789"
    assert payload["parameters"] == [{"name": "CODE", "value": "12345678"}]
    assert result == "12345"


def test_sms_ir_rejects_invalid_phone_and_missing_configuration():
    with pytest.raises(SmsDeliveryError):
        normalize_iran_mobile("12345")
    with pytest.raises(SmsDeliveryError):
        send_verification_code(
            api_key="", mobile="09123456789", template_id=123456,
            parameter_name="CODE", value="12345678",
        )
