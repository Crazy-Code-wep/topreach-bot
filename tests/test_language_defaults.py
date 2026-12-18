import unittest
from unittest.mock import patch

from api import index as bot


class LanguageDefaultTests(unittest.TestCase):
    def test_verified_egypt_sets_arabic_first_visit_default(self):
        user = {}
        self.assertTrue(bot.apply_ip_default_language(user, "EG"))
        self.assertEqual(user["language"], "ar")
        self.assertEqual(user["language_source"], "ip_default")

    def test_verified_non_egypt_sets_english_first_visit_default(self):
        user = {}
        self.assertTrue(bot.apply_ip_default_language(user, "US"))
        self.assertEqual(user["language"], "en")
        self.assertEqual(user["language_source"], "ip_default")

    def test_manual_english_on_egyptian_account_is_preserved(self):
        user = {"language": "en", "language_source": "user"}
        self.assertFalse(bot.apply_ip_default_language(user, "EG"))
        self.assertEqual(user["language"], "en")

    def test_manual_arabic_on_foreign_account_is_preserved(self):
        user = {"language": "ar", "language_source": "user"}
        self.assertFalse(bot.apply_ip_default_language(user, "US"))
        self.assertEqual(user["language"], "ar")

    def test_legacy_saved_language_without_source_is_preserved(self):
        # The old record cannot reveal whether this value was manually chosen.
        user = {"language": "ar"}
        self.assertFalse(bot.apply_ip_default_language(user, "US"))
        self.assertEqual(user["language"], "ar")
        self.assertNotIn("language_source", user)

    def test_ip_default_is_used_after_country_verification(self):
        user = {
            "language": "ar",
            "language_source": "ip_default",
            "wallet_country": "US",
            "wallet_country_verified": True,
        }
        with patch.object(bot, "get_user", return_value=user):
            self.assertEqual(bot.user_lang("123"), "en")

    def test_unverified_account_keeps_arabic_fallback(self):
        with patch.object(bot, "get_user", return_value={"id": "123"}):
            self.assertEqual(bot.user_lang("123"), "ar")


if __name__ == "__main__":
    unittest.main()
