import unittest
from unittest.mock import patch

from api import index as bot


class LanguageDefaultTests(unittest.TestCase):
    def test_telegram_arabic_sets_arabic_first_visit_default(self):
        user = {}
        self.assertTrue(bot.apply_telegram_default_language(user, "ar-EG"))
        self.assertEqual(user["language"], "ar")
        self.assertEqual(user["language_source"], "telegram")

    def test_telegram_english_sets_english_first_visit_default(self):
        user = {}
        self.assertTrue(bot.apply_telegram_default_language(user, "en-US"))
        self.assertEqual(user["language"], "en")
        self.assertEqual(user["language_source"], "telegram")

    def test_other_telegram_languages_fall_back_to_english(self):
        user = {}
        self.assertTrue(bot.apply_telegram_default_language(user, "fr"))
        self.assertEqual(user["language"], "en")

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

    def test_user_language_uses_saved_telegram_preference(self):
        user = {"language": "en", "language_source": "telegram"}
        with patch.object(bot, "get_user", return_value=user):
            self.assertEqual(bot.user_lang("123"), "en")

    def test_user_language_falls_back_to_english_before_telegram_update(self):
        with patch.object(bot, "get_user", return_value={"id": "123"}):
            self.assertEqual(bot.user_lang("123"), "en")


if __name__ == "__main__":
    unittest.main()
