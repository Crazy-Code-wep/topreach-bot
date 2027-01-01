import json
import unittest
from unittest.mock import patch

from api import index as bot


class FakeRedis:
    def __init__(self):
        self.values = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True

    def get(self, key):
        return self.values.get(key)

    def delete(self, key):
        self.values.pop(key, None)
        return 1

    def scan(self, cursor=0, match=None, count=100):
        prefix = match[:-1] if match and match.endswith("*") else (match or "")
        keys = [key for key in self.values if key.startswith(prefix)]
        return 0, keys


class AdminNotificationDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.original_redis = bot.redis
        self.original_redis_down = bot.REDIS_DOWN
        bot.redis = FakeRedis()
        bot.REDIS_DOWN = False

    def tearDown(self):
        bot.redis = self.original_redis
        bot.REDIS_DOWN = self.original_redis_down

    def _record(self, operation_id):
        digest = bot.hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
        return bot._load_admin_notification(bot.ADMIN_NOTIFICATION_PREFIX + digest)

    def test_success_is_persisted_and_duplicate_is_not_resent(self):
        with patch.object(bot, "notify_admin_event", return_value=True) as send:
            self.assertTrue(bot.enqueue_admin_notification("refresh-1", "Done", "Catalog updated"))
            self.assertTrue(bot.enqueue_admin_notification("refresh-1", "Done", "Catalog updated"))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self._record("refresh-1")["state"], "sent")

    def test_failure_is_persisted_for_later_retry(self):
        with patch.object(bot, "notify_admin_event", return_value=False) as send:
            self.assertFalse(bot.enqueue_admin_notification("refresh-2", "Done", "Catalog updated"))
        record = self._record("refresh-2")
        self.assertEqual(record["state"], "failed")
        self.assertEqual(record["attempts"], 1)
        self.assertGreater(record["next_retry_at"], 0)
        self.assertTrue(bot.admin_notification_is_persisted("refresh-2"))
        self.assertEqual(send.call_count, 1)

    def test_due_notification_is_retried_by_worker(self):
        with patch.object(bot, "notify_admin_event", side_effect=[False, True]) as send:
            self.assertFalse(bot.enqueue_admin_notification("refresh-3", "Done", "Catalog updated"))
            record = self._record("refresh-3")
            digest = bot.hashlib.sha256(b"refresh-3").hexdigest()
            key = bot.ADMIN_NOTIFICATION_PREFIX + digest
            record["next_retry_at"] = 0
            bot._save_admin_notification(key, record)
            result = bot.process_pending_admin_notifications(limit=20)
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(self._record("refresh-3")["state"], "sent")
        self.assertEqual(send.call_count, 2)

    def test_future_retry_is_not_sent_early(self):
        with patch.object(bot, "notify_admin_event", return_value=False) as send:
            self.assertFalse(bot.enqueue_admin_notification("refresh-4", "Done", "Catalog updated"))
            result = bot.process_pending_admin_notifications(limit=20)
        self.assertEqual(result["checked"], 0)
        self.assertEqual(result["pending"], 1)
        self.assertEqual(send.call_count, 1)


    def test_supplier_failure_does_not_refresh_fx_or_replace_catalog(self):
        with patch.object(bot, "supplier_request", return_value=[]), \
             patch.object(bot, "refresh_usd_egp") as refresh_fx, \
             patch.object(bot, "db_set_strict") as persist:
            with self.assertRaises(ValueError):
                bot.run_supplier_catalog_refresh(operation_id="failed-provider-fetch", source="qstash")
        refresh_fx.assert_not_called()
        persist.assert_not_called()


    def test_missing_redis_is_not_reported_as_durably_queued(self):
        with patch.object(bot, "redis", None):
            self.assertFalse(bot.admin_notification_is_persisted("refresh-without-redis"))


if __name__ == "__main__":
    unittest.main()
