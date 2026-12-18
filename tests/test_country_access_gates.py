import unittest
from unittest.mock import patch

from api import index as bot


class CountryAccessGateTests(unittest.TestCase):
    def test_unverified_users_cannot_open_service_account_or_api_text_menus(self):
        restricted = (
            "🔎 بحث عن خدمة",
            "🏠 القائمة",
            "🚀 خدمات التزويد",
            "👤 حسابي",
            "🔌 قسم API",
        )
        for text in restricted:
            with self.subTest(text=text), \
                 patch.object(bot, "is_admin", return_value=False), \
                 patch.object(bot, "has_verified_wallet_country", return_value=False), \
                 patch.object(bot, "clear_state") as clear_state, \
                 patch.object(bot, "send") as send, \
                 patch.object(bot, "customer_plats_page") as catalog:
                bot.handle_text("123456789", "123456789", text)
                clear_state.assert_called_once_with("123456789")
                send.assert_called_once()
                self.assertIn("wallet_country_verify", str(send.call_args))
                catalog.assert_not_called()

    def test_unverified_users_cannot_open_api_inline_menu(self):
        for callback in ("menu_api", "api_generate", "api_status"):
            with self.subTest(callback=callback), \
                 patch.object(bot, "is_admin", return_value=False), \
                 patch.object(bot, "has_verified_wallet_country", return_value=False), \
                 patch.object(bot, "edit") as edit:
                bot.handle_cb("123456789", "123456789", 1, callback)
                edit.assert_called_once()
                self.assertIn("wallet_country_verify", str(edit.call_args))


if __name__ == "__main__":
    unittest.main()
