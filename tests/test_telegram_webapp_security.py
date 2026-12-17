import hashlib
import hmac
import json
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from api import index as bot


class TelegramWebAppVerificationTests(unittest.TestCase):
    def _signed_init_data(self, token, uid, auth_date):
        fields = {
            "auth_date": str(auth_date),
            "user": json.dumps({"id": uid, "first_name": "Test"}, separators=(",", ":")),
        }
        check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        secret = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
        fields["hash"] = hmac.new(secret, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        return urlencode(fields)

    def test_valid_recent_init_data_returns_telegram_user_id(self):
        token = "test-bot-token"
        now = 1_800_000_000
        signed = self._signed_init_data(token, 123456789, now - 30)
        with patch.object(bot, "BOT_TOKEN", token), patch.object(bot.time, "time", return_value=now):
            self.assertEqual(bot.verify_telegram_webapp_init_data(signed), {"uid": "123456789", "auth_date": now - 30})

    def test_expired_init_data_is_rejected(self):
        token = "test-bot-token"
        now = 1_800_000_000
        signed = self._signed_init_data(token, 123456789, now - 601)
        with patch.object(bot, "BOT_TOKEN", token), patch.object(bot.time, "time", return_value=now):
            self.assertIsNone(bot.verify_telegram_webapp_init_data(signed))

    def test_tampered_init_data_is_rejected(self):
        token = "test-bot-token"
        now = 1_800_000_000
        signed = self._signed_init_data(token, 123456789, now - 10).replace("123456789", "987654321")
        with patch.object(bot, "BOT_TOKEN", token), patch.object(bot.time, "time", return_value=now):
            self.assertIsNone(bot.verify_telegram_webapp_init_data(signed))


if __name__ == "__main__":
    unittest.main()
