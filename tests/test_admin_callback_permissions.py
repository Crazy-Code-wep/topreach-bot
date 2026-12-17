import unittest
from unittest.mock import patch

from api import index as bot


class AdminCallbackPermissionTests(unittest.TestCase):
    def test_supplier_api_management_callbacks_are_owner_only(self):
        callbacks = (
            "api_set_key",
            "api_set_fx",
            "api_auto_fx",
            "api_test",
            "api_fetch",
            "api_import_all",
            "api_mode:automatic",
            "api_import:123",
            "api_link_page:123:0",
            "api_link:123:456",
        )
        for callback in callbacks:
            with self.subTest(callback=callback), \
                 patch.object(bot, "is_admin", return_value=False), \
                 patch.object(bot, "has_verified_wallet_country", return_value=True), \
                 patch.object(bot, "edit") as edit, \
                 patch.object(bot, "save_state") as save_state, \
                 patch.object(bot, "supplier_request") as supplier_request:
                bot.handle_cb("123456789", "123456789", 1, callback)
                edit.assert_called_once()
                self.assertIn("مالك البوت فقط", str(edit.call_args))
                save_state.assert_not_called()
                supplier_request.assert_not_called()

    def test_customer_api_key_controls_are_not_mistaken_for_supplier_admin(self):
        with patch.object(bot, "is_admin", return_value=False), \
             patch.object(bot, "has_verified_wallet_country", return_value=True), \
             patch.object(bot, "get_user", return_value={"id": "123456789"}), \
             patch.object(bot, "user_api_text", return_value="API settings"), \
             patch.object(bot, "user_api_kb", return_value=[]), \
             patch.object(bot, "edit") as edit:
            bot.handle_cb("123456789", "123456789", 1, "api_show")
            self.assertTrue(edit.called)
            self.assertNotIn("مالك البوت فقط", str(edit.call_args))


if __name__ == "__main__":
    unittest.main()
