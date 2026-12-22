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
            self.assertEqual(bot.verify_telegram_webapp_init_data(signed), {"uid": "123456789", "auth_date": now - 30, "language_code": ""})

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

    def test_wallet_country_mini_app_has_https_production_fallback(self):
        self.assertTrue(bot.WALLET_COUNTRY_APP_URL.startswith("https://"))
        self.assertTrue(bot.WALLET_COUNTRY_APP_URL.endswith("/wallet-country"))

    def test_country_is_taken_from_vercel_header_not_client_json(self):
        user = {
            "id": "123456789",
            "wallet_country_verified": False,
            "wallet_currency": "EGP",
        }
        with patch.object(bot, "verify_telegram_webapp_init_data", return_value={"uid": "123456789", "auth_date": 1_800_000_000}), \
             patch.object(bot, "get_user", return_value=user), \
             patch.object(bot, "save_user") as save_user:
            response = bot.app.test_client().post(
                "/wallet-country",
                json={"initData": "signed-data", "country": "EG"},
                headers={"X-Vercel-IP-Country": "US"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["country"], "US")
        self.assertEqual(response.get_json()["currency"], "USD")
        self.assertEqual(user["wallet_country"], "US")
        save_user.assert_called_once_with(user)

    def test_missing_trusted_country_header_does_not_verify_wallet(self):
        user = {
            "id": "123456789",
            "wallet_country_verified": False,
            "wallet_currency": "EGP",
        }
        with patch.object(bot, "verify_telegram_webapp_init_data", return_value={"uid": "123456789", "auth_date": 1_800_000_000}), \
             patch.object(bot, "get_user", return_value=user), \
             patch.object(bot, "save_user") as save_user:
            response = bot.app.test_client().post(
                "/wallet-country",
                json={"initData": "signed-data", "country": "EG"},
            )
        self.assertEqual(response.status_code, 503)
        self.assertFalse(user.get("wallet_country_verified"))
        save_user.assert_not_called()


if __name__ == "__main__":
    unittest.main()
