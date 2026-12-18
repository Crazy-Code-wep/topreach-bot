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


    def test_each_delegated_admin_section_checks_its_own_permission(self):
        cases = {
            "products": ("admin_products", "admin_products_page:2", "mplat:1", "mserv:1", "mdel:1", "medit_1", "sub_toggle:1", "svc_toggle:1", "svc_input:1", "admin_add", "admin_search_service"),
            "cats": ("admin_cats", "cat_view:1", "cat_toggle:1", "cat_del:1", "cat_rename:1", "cat_emoji:1", "cat_add_new"),
            "users": ("admin_users",),
            "search": ("admin_search", "admin_search_order"),
            "orders": (
                "admin_orders", "ao_filter:processing", "ao_view:123",
                "ao_proc:123", "ao_done:123", "ao_refund:123",
                "ao_supplierid:123", "ao_api_status:123",
            ),
        }
        for permission, callbacks in cases.items():
            for callback in callbacks:
                with self.subTest(permission=permission, callback=callback), \
                     patch.object(bot, "is_admin", return_value=False), \
                     patch.object(bot, "has_perm", return_value=False), \
                     patch.object(bot, "has_verified_wallet_country", return_value=True), \
                     patch.object(bot, "edit") as edit:
                    bot.handle_cb("123456789", "123456789", 1, callback)
                    edit.assert_called_once()
                    self.assertTrue(
                        any(message in str(edit.call_args)
                            for message in ("صلاحية", "غير مسموح")),
                        msg="Delegated callback was not denied: " + callback,
                    )

    def test_owner_only_financial_and_database_callbacks_reject_non_admins(self):
        callbacks = (
            "admin_payments", "payment_set_binance_uid", "admin_api",
            "db_backup", "db_restore_start", "db_restore_confirm",
            "db_restore_cancel", "broadcast_start", "broadcast_confirm",
            "broadcast_next", "broadcast_cancel",
        )
        for callback in callbacks:
            with self.subTest(callback=callback), \
                 patch.object(bot, "is_admin", return_value=False), \
                 patch.object(bot, "has_perm", return_value=True), \
                 patch.object(bot, "has_verified_wallet_country", return_value=True), \
                 patch.object(bot, "edit") as edit, \
                 patch.object(bot, "execute_database_restore") as restore, \
                 patch.object(bot, "broadcast_send_batch") as broadcast:
                bot.handle_cb("123456789", "123456789", 1, callback)
                edit.assert_called_once()
                self.assertTrue(
                    any(word in str(edit.call_args).lower()
                        for word in ("الأدمن", "أدمن", "مالك البوت", "admin")),
                    msg="Callback did not return an owner-only denial: " + callback,
                )
                restore.assert_not_called()
                broadcast.assert_not_called()

    def test_admin_back_requires_admin_access(self):
        with patch.object(bot, "is_admin", return_value=False), \
             patch.object(bot, "can_admin", return_value=False), \
             patch.object(bot, "has_verified_wallet_country", return_value=True), \
             patch.object(bot, "edit") as edit:
            bot.handle_cb("123456789", "123456789", 1, "admin_back")
            edit.assert_called_once()
            self.assertIn("مش أدمن", str(edit.call_args))


    def test_service_removal_refund_helper_only_targets_smmx_provider_services(self):
        records = [
            {"supplier": "smmxserver", "supplier_service_id": "101"},
            {"supplier": "manual", "supplier_service_id": "202"},
            {"supplier": "smmxserver", "supplier_service_id": ""},
            {"supplier": "SMMXServer", "supplier_service_id": "303"},
        ]
        with patch.object(bot, "refund_pending_orders_for_removed_services", return_value=2) as refund:
            result = bot.refund_pending_orders_before_service_removal(records)
        self.assertEqual(result, 2)
        refund.assert_called_once_with({"101", "303"})

    def test_service_removal_refund_helper_skips_non_provider_services(self):
        with patch.object(bot, "refund_pending_orders_for_removed_services") as refund:
            result = bot.refund_pending_orders_before_service_removal([
                {"supplier": "manual", "supplier_service_id": "local-1"}
            ])
        self.assertEqual(result, 0)
        refund.assert_not_called()

    def test_removed_service_refund_skips_supplier_id_present_only_in_pending_copy(self):
        pending = [{
            "no": 77, "uid": "123456789", "supplier": "SMMXServer",
            "supplier_service_id": "101", "supplier_order_id": "provider-900",
            "status": "pending", "total": 10,
        }]
        all_orders = [{
            "no": 77, "uid": "123456789", "supplier": "smmxserver",
            "supplier_service_id": "101", "status": "pending", "total": 10,
        }]
        with patch.object(bot, "get_list", side_effect=[pending, all_orders]), \
             patch.object(bot, "settle_order_atomic") as settle:
            result = bot.refund_pending_orders_for_removed_services({"101"})
        self.assertEqual(result, 0)
        settle.assert_not_called()

    def test_removed_service_refund_requires_both_order_copies_pending(self):
        pending = [{
            "no": 78, "uid": "123456789", "supplier": "smmxserver",
            "supplier_service_id": "102", "status": "processing", "total": 10,
        }]
        all_orders = [{
            "no": 78, "uid": "123456789", "supplier": "smmxserver",
            "supplier_service_id": "102", "status": "pending", "total": 10,
        }]
        with patch.object(bot, "get_list", side_effect=[pending, all_orders]), \
             patch.object(bot, "settle_order_atomic") as settle:
            result = bot.refund_pending_orders_for_removed_services({"102"})
        self.assertEqual(result, 0)
        settle.assert_not_called()


    def test_removed_service_refund_requires_matching_provider_and_service_identity(self):
        mismatched_pairs = (
            (
                {"supplier": "smmxserver", "supplier_service_id": "101"},
                {"supplier": "smmxserver", "supplier_service_id": "102"},
            ),
            (
                {"supplier": "smmxserver", "supplier_service_id": "101"},
                {"supplier": "manual", "supplier_service_id": "101"},
            ),
        )
        for all_identity, pending_identity in mismatched_pairs:
            with self.subTest(all_identity=all_identity, pending_identity=pending_identity):
                all_order = {
                    "no": 79, "uid": "123456789", "status": "pending",
                    "total": 10, **all_identity,
                }
                pending_order = {
                    "no": 79, "uid": "123456789", "status": "pending",
                    "total": 10, **pending_identity,
                }
                with patch.object(bot, "get_list", side_effect=[
                    [pending_order], [all_order]
                ]), patch.object(bot, "settle_order_atomic") as settle:
                    result = bot.refund_pending_orders_for_removed_services({"101"})
                self.assertEqual(result, 0)
                settle.assert_not_called()


if __name__ == "__main__":
    unittest.main()
