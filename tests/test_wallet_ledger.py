import unittest

from api import index as bot


class WalletLedgerTests(unittest.TestCase):
    def test_legacy_balance_migrates_only_to_egp(self):
        user = {"id": "1", "topup": 25.5, "held": 3.25}
        self.assertTrue(bot.ensure_wallet_schema(user))
        self.assertEqual(user["wallets"]["EGP"], {"available": 25.5, "held": 3.25})
        self.assertEqual(user["wallets"]["USD"], {"available": 0.0, "held": 0.0})
        self.assertFalse(user["wallet_country_verified"])

    def test_incomplete_versioned_wallet_schema_is_repaired(self):
        user = {
            "id": "7",
            "wallet_schema_version": 1,
            "wallets": {"EGP": {"available": 4.5}},
        }
        self.assertTrue(bot.ensure_wallet_schema(user))
        self.assertEqual(user["wallets"]["EGP"], {"available": 4.5, "held": 0.0})
        self.assertEqual(user["wallets"]["USD"], {"available": 0.0, "held": 0.0})

    def test_corrupted_negative_or_non_finite_wallet_is_rejected(self):
        for value in (-1, float("nan"), float("inf")):
            user = {
                "id": "8",
                "wallet_schema_version": 1,
                "wallets": {
                    "EGP": {"available": value, "held": 0},
                    "USD": {"available": 0, "held": 0},
                },
            }
            with self.assertRaises(ValueError):
                bot.wallet_balance(user, "EGP")

    def test_currency_ledgers_are_isolated(self):
        user = {"id": "2", "topup": 0, "held": 0}
        bot.ensure_wallet_schema(user)
        bot.wallet_credit(user, 10, "USD")
        self.assertEqual(bot.wallet_balance(user, "USD"), 10)
        self.assertEqual(bot.wallet_balance(user, "EGP"), 0)
        self.assertEqual(user["topup"], 0)

    def test_reserve_and_refund_release_preserve_wallet_currency(self):
        user = {"id": "3", "topup": 0, "held": 0}
        bot.ensure_wallet_schema(user)
        bot.wallet_credit(user, 20, "USD")
        self.assertTrue(bot.wallet_reserve(user, 7.35, "USD"))
        self.assertEqual(bot.wallet_balance(user, "USD"), 12.65)
        self.assertEqual(bot.wallet_balance(user, "USD", "held"), 7.35)
        bot.wallet_release(user, 7.35, "USD", refund=True)
        self.assertEqual(bot.wallet_balance(user, "USD"), 20)
        self.assertEqual(bot.wallet_balance(user, "USD", "held"), 0)

    def test_insufficient_reserve_does_not_change_balances(self):
        user = {"id": "4", "topup": 0, "held": 0}
        bot.ensure_wallet_schema(user)
        bot.wallet_credit(user, 2, "EGP")
        self.assertFalse(bot.wallet_reserve(user, 3, "EGP"))
        self.assertEqual(bot.wallet_balance(user, "EGP"), 2)
        self.assertEqual(bot.wallet_balance(user, "EGP", "held"), 0)

    def test_release_cannot_exceed_held_balance(self):
        user = {"id": "5", "topup": 0, "held": 0}
        bot.ensure_wallet_schema(user)
        with self.assertRaises(ValueError):
            bot.wallet_release(user, 1, "EGP", refund=True)

    def test_credit_rejects_non_positive_amount(self):
        user = {"id": "6", "topup": 0, "held": 0}
        bot.ensure_wallet_schema(user)
        for amount in (0, -1):
            with self.assertRaises(ValueError):
                bot.wallet_credit(user, amount, "EGP")


if __name__ == "__main__":
    unittest.main()
