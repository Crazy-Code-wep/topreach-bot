import os
import unittest

from api import account_market


class AccountMarketplaceSecurityTests(unittest.TestCase):
    def setUp(self):
        self.previous_secret = os.environ.get("TOPREACH_ENCRYPTION_SECRET")
        os.environ["TOPREACH_ENCRYPTION_SECRET"] = "test-only-topreach-account-market-secret-2026"

    def tearDown(self):
        if self.previous_secret is None:
            os.environ.pop("TOPREACH_ENCRYPTION_SECRET", None)
        else:
            os.environ["TOPREACH_ENCRYPTION_SECRET"] = self.previous_secret

    def test_credentials_are_encrypted_and_round_trip(self):
        credentials = {
            "username": "seller@example.test",
            "password": "do-not-log-this-password",
            "recovery_email": "recovery@example.test",
        }
        encrypted = account_market._encrypt(credentials)
        self.assertNotIn(credentials["password"], encrypted)
        self.assertEqual(account_market._decrypt(encrypted), credentials)

    def test_missing_encryption_secret_disables_market(self):
        os.environ.pop("TOPREACH_ENCRYPTION_SECRET", None)
        self.assertFalse(account_market.encryption_ready())
        with self.assertRaises(RuntimeError):
            account_market._encrypt({"password": "secret"})

    def test_money_uses_two_decimal_places(self):
        self.assertEqual(str(account_market._money("100.005")), "100.01")

    def test_money_rejects_zero_negative_and_non_finite(self):
        for value in ("0", "-1", "NaN", "Infinity", "not-a-number"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    account_market._money(value)

    def test_marketplace_keys_are_namespaced(self):
        self.assertTrue(account_market._key("listing:1").startswith("topreach:account_market:"))
        self.assertNotEqual(account_market._key("listing:1"), "topreach:services")

    def test_sensitive_market_flows_require_private_chat(self):
        self.assertTrue(account_market._private_chat("12345", 12345))
        self.assertFalse(account_market._private_chat("12345", "-1001234567890"))
        self.assertFalse(account_market.handle_text("12345", "-1001234567890", "password=secret", 99))

    def test_marketplace_stays_closed_until_seller_payouts_are_enabled(self):
        os.environ.pop("ACCOUNT_MARKET_PAYOUTS_ENABLED", None)
        self.assertFalse(account_market.payout_ready())
        result = account_market.create_purchase("buyer", "1")
        self.assertEqual(result["code"], "payout_unavailable")


if __name__ == "__main__":
    unittest.main()
