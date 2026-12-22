import unittest
from unittest.mock import patch

from api import index as bot


class LanguageDefaultTests(unittest.TestCase):
    def test_telegram_arabic_sets_arabic_first_visit_default(self):
        user = {}
        self.assertTrue(bot.apply_telegram_default_language(user, "ar"))
        self.assertEqual(user["language"], "ar")
        self.assertEqual(user["language_source"], "telegram")

    def test_telegram_english_sets_english_first_visit_default(self):
        user = {}
        self.assertTrue(bot.apply_telegram_default_language(user, "en-US"))
        self.assertEqual(user["language"], "en")
        self.assertEqual(user["language_source"], "telegram")

    def test_non_arabic_telegram_languages_default_to_english(self):
        self.assertEqual(bot.telegram_default_language("fr"), "en")
        self.assertEqual(bot.telegram_default_language("de-DE"), "en")

    def test_manual_english_is_preserved(self):
        user = {"language": "en", "language_source": "user"}
        self.assertFalse(bot.apply_telegram_default_language(user, "ar"))
        self.assertEqual(user["language"], "en")

    def test_manual_arabic_is_preserved(self):
        user = {"language": "ar", "language_source": "user"}
        self.assertFalse(bot.apply_telegram_default_language(user, "en"))
        self.assertEqual(user["language"], "ar")

    def test_legacy_saved_language_without_source_is_preserved(self):
        user = {"language": "ar"}
        self.assertFalse(bot.apply_telegram_default_language(user, "en"))
        self.assertEqual(user["language"], "ar")
        self.assertNotIn("language_source", user)

    def test_country_verification_does_not_override_telegram_language(self):
        user = {
            "language": "ar",
            "language_source": "telegram",
            "wallet_country": "US",
            "wallet_country_verified": True,
        }
        with patch.object(bot, "get_user", return_value=user):
            self.assertEqual(bot.user_lang("123"), "ar")

    def test_uninitialized_user_defaults_to_english_until_telegram_locale_is_applied(self):
        with patch.object(bot, "get_user", return_value={"id": "123"}):
            self.assertEqual(bot.user_lang("123"), "en")


if __name__ == "__main__":
    unittest.main()
