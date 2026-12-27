import json
import os
import unittest
from unittest.mock import ANY, patch
from concurrent.futures import ThreadPoolExecutor

import redis as redis_lib

from api import index as bot


class UpstashCompatibleRedis:
    """Adapt redis-py to the Upstash SDK eval(script, keys=[], args=[]) interface."""

    def __init__(self, client):
        self.client = client

    def eval(self, script, keys=None, args=None):
        keys = list(keys or [])
        args = list(args or [])
        return self.client.eval(script, len(keys), *(keys + args))

    def get(self, key):
        return self.client.get(key)

    def set(self, key, value):
        return self.client.set(key, value)

    def incr(self, key):
        return self.client.incr(key)


class AtomicWalletTransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        client = redis_lib.Redis.from_url(
            os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6379/0"),
            decode_responses=False,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        client.ping()
        cls.client = client
        cls.original_redis = bot.redis
        cls.original_db_backend = bot.DB_BACKEND

    @classmethod
    def tearDownClass(cls):
        bot.redis = cls.original_redis
        bot.DB_BACKEND = cls.original_db_backend
        cls.client.close()

    def setUp(self):
        self.client.flushdb()
        bot.redis = UpstashCompatibleRedis(self.client)
        bot.DB_BACKEND = "upstash-redis"
        bot.REDIS_DOWN = False
        bot.MEM.clear()
        bot.MEM_TS.clear()
        self.uid = "900001"
        self._write_user(10.0)

    def _write_user(self, usd_available):
        user = {
            "id": self.uid,
            "topup": 0.0,
            "held": 0.0,
            "wallet_schema_version": 1,
            "wallets": {
                "EGP": {"available": 0.0, "held": 0.0},
                "USD": {"available": usd_available, "held": 0.0},
            },
            "wallet_country": "US",
            "wallet_country_verified": True,
            "wallet_currency": "USD",
            "_record_version": 0,
            "orders": [],
        }
        self.client.set(f"topreach:user:{self.uid}", json.dumps(user))
        self.client.set("topreach:pending_orders", "[]")
        self.client.set("topreach:all_orders", "[]")
        self.client.set("topreach:pending_topup", "[]")
        self.client.set("topreach:all_topups", "[]")
        self.client.set("topreach:counter", "0")
        bot.MEM.clear()
        bot.MEM_TS.clear()

    def _order(self, amount=1.25, **extra):
        order = {
            "uid": self.uid,
            "sid": "service-1",
            "name": "Test service",
            "link": "https://example.com/profile",
            "qty": 100,
            "total": round(amount * 56.2, 2),
            "status": "pending",
            "supplier": "manual",
            "wallet_currency": "USD",
            "wallet_total": amount,
            "currency": "USD",
        }
        order.update(extra)
        return order

    def _user(self):
        return json.loads(self.client.get(f"topreach:user:{self.uid}"))

    def _list(self, key):
        raw = self.client.get(key)
        return json.loads(raw) if raw else []

    def test_manual_processing_transition_updates_both_queues_atomically(self):
        created = bot.create_order_atomic(self.uid, self._order(1.0), "manual-processing")
        no = created["order"]["no"]
        changed = bot.mark_order_processing_atomic(no, self.uid)
        self.assertTrue(changed["ok"])
        self.assertEqual(self._list("topreach:all_orders")[0]["status"], "processing")
        self.assertEqual(self._list("topreach:pending_orders")[0]["status"], "processing")

    def test_processing_transition_rejects_stale_or_ambiguous_orders(self):
        created = bot.create_order_atomic(
            self.uid, self._order(1.0, supplier="smmxserver"), "unconfirmed-processing"
        )
        no = created["order"]["no"]
        blocked = bot.mark_order_processing_atomic(no, self.uid)
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["code"], "supplier_submission_unconfirmed")
        self.assertEqual(self._list("topreach:all_orders")[0]["status"], "pending")
        self.assertEqual(self._user()["wallets"]["USD"]["held"], 1.0)

        attached = bot.update_supplier_submission_atomic(
            no, self.uid, "attached", supplier_order_id="provider-atomic-1"
        )
        self.assertTrue(attached["ok"])
        settled = bot.settle_order_atomic(no, "refunded", reason="test-settlement")
        self.assertFalse(settled["ok"])
        self.assertEqual(settled["code"], "supplier_order_not_cancelled")
        stale = bot.mark_order_processing_atomic(no, self.uid)
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["code"], "invalid_order_status")

    def test_order_creation_is_atomic_and_idempotent(self):
        order = self._order(1.25)
        first = bot.create_order_atomic(self.uid, order, "telegram-message-1")
        self.assertTrue(first["ok"])
        self.assertEqual(first["order"]["no"], 1)
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 8.75, "held": 1.25})

        duplicate = bot.create_order_atomic(self.uid, order, "telegram-message-1")
        self.assertTrue(duplicate["ok"])
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 8.75, "held": 1.25})
        self.assertEqual(len(self._list("topreach:pending_orders")), 1)
        self.assertEqual(len(self._list("topreach:all_orders")), 1)

    def test_reused_idempotency_key_with_different_order_is_rejected(self):
        first = bot.create_order_atomic(self.uid, self._order(1.25), "same-key")
        self.assertTrue(first["ok"])
        changed = self._order(2.0, qty=200)
        result = bot.create_order_atomic(self.uid, changed, "same-key")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "idempotency_conflict")
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 8.75, "held": 1.25})

    def test_concurrent_orders_cannot_overdraw_wallet(self):
        self._write_user(10.0)
        orders = [
            (self._order(7.0), "concurrent-a"),
            (self._order(7.0), "concurrent-b"),
        ]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda item: bot.create_order_atomic(self.uid, item[0], item[1]), orders))
        self.assertEqual(sum(1 for result in results if result.get("ok")), 1)
        self.assertEqual(sum(1 for result in results if result.get("code") == "insufficient_funds"), 1)
        user = self._user()
        self.assertGreaterEqual(user["wallets"]["USD"]["available"], 0)
        self.assertEqual(user["wallets"]["USD"]["available"], 3.0)
        self.assertEqual(user["wallets"]["USD"]["held"], 7.0)
        self.assertEqual(len(self._list("topreach:all_orders")), 1)

    def test_legacy_wallet_schema_cannot_create_order_using_stale_verified_currency(self):
        user = self._user()
        user.pop("wallet_schema_version", None)
        user.pop("wallets", None)
        user["topup"] = 25.0
        user["held"] = 0.0
        user["wallet_country_verified"] = True
        user["wallet_currency"] = "USD"
        self.client.set(f"topreach:user:{self.uid}", json.dumps(user))
        result = bot.create_order_atomic(self.uid, self._order(1.0), "legacy-wallet-stale-country")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "wallet_schema_migrated_reverify_country")
        migrated = self._user()
        self.assertFalse(migrated["wallet_country_verified"])
        self.assertEqual(migrated["wallet_currency"], "EGP")
        self.assertEqual(migrated["wallets"]["USD"]["available"], 0.0)
        self.assertEqual(self._list("topreach:all_orders"), [])

    def test_corrupted_wallet_balance_blocks_atomic_order_creation(self):
        user = self._user()
        user["wallets"]["USD"]["available"] = -1.0
        self.client.set(f"topreach:user:{self.uid}", json.dumps(user))
        result = bot.create_order_atomic(self.uid, self._order(1.0), "corrupt-wallet")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "invalid_wallet_balance")
        self.assertEqual(self._user()["wallets"]["USD"]["available"], -1.0)
        self.assertEqual(self._list("topreach:all_orders"), [])

    def test_settlement_rejects_pending_archive_financial_mismatch(self):
        created = bot.create_order_atomic(self.uid, self._order(2.5), "settlement-mismatch")
        no = created["order"]["no"]
        pending = self._list("topreach:pending_orders")
        pending[0]["wallet_total"] = 1.0
        self.client.set("topreach:pending_orders", json.dumps(pending))

        result = bot.settle_order_atomic(no, "refunded", reason="tampered-pending")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "order_records_mismatch")
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 7.5, "held": 2.5})
        self.assertEqual(self._list("topreach:all_orders")[0]["status"], "pending")

    def test_settlement_rejects_missing_pending_mirror(self):
        created = bot.create_order_atomic(self.uid, self._order(1.5), "settlement-missing-pending")
        no = created["order"]["no"]
        self.client.set("topreach:pending_orders", "[]")

        result = bot.settle_order_atomic(no, "refunded", reason="missing-pending")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "order_records_mismatch")
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 8.5, "held": 1.5})

    def test_earnings_wallet_reservation_and_refund_keep_topup_separate(self):
        user = self._user()
        user["earnings"] = {"EGP": 0.0, "USD": 5.0}
        user["earnings_held"] = {"EGP": 0.0, "USD": 0.0}
        self.client.set(f"topreach:user:{self.uid}", json.dumps(user))
        order = self._order(2.0, wallet_bucket="earnings")
        created = bot.create_order_atomic(self.uid, order, "earnings-wallet-order")
        self.assertTrue(created["ok"], created)
        held = self._user()
        self.assertEqual(held["earnings"]["USD"], 3.0)
        self.assertEqual(held["earnings_held"]["USD"], 2.0)
        self.assertEqual(held["wallets"]["USD"]["available"], 10.0)
        self.assertEqual(held["wallets"]["USD"]["held"], 0.0)
        refunded = bot.settle_order_atomic(created["order"]["no"], "refunded", reason="test")
        self.assertTrue(refunded["ok"], refunded)
        restored = self._user()
        self.assertEqual(restored["earnings"]["USD"], 5.0)
        self.assertEqual(restored["earnings_held"]["USD"], 0.0)
        self.assertEqual(restored["wallets"]["USD"]["available"], 10.0)
        self.assertEqual(restored["wallets"]["USD"]["held"], 0.0)

    def test_refund_restores_exact_currency_once(self):
        created = bot.create_order_atomic(self.uid, self._order(2.5), "refund-order")
        no = created["order"]["no"]
        refunded = bot.settle_order_atomic(no, "refunded", reason="test")
        self.assertTrue(refunded["ok"])
        self.assertEqual(refunded["wallet_currency"], "USD")
        self.assertEqual(refunded["wallet_total"], 2.5)
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 10.0, "held": 0.0})
        self.assertEqual(self._list("topreach:pending_orders"), [])
        again = bot.settle_order_atomic(no, "refunded", reason="duplicate")
        self.assertFalse(again["ok"])
        self.assertEqual(again["code"], "already_settled")
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 10.0, "held": 0.0})

    def test_deleted_service_refunds_only_untouched_pending_order(self):
        created = bot.create_order_atomic(self.uid, self._order(1.75), "deleted-service")
        no = created["order"]["no"]
        result = bot.settle_order_atomic(no, "refunded_service_removed", reason="service_deleted")
        self.assertTrue(result["ok"])
        self.assertEqual(result["order"]["status"], "refunded_service_removed")
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 10.0, "held": 0.0})
        self.assertEqual(self._list("topreach:pending_orders"), [])
        repeated = bot.settle_order_atomic(no, "refunded_service_removed", reason="duplicate")
        self.assertFalse(repeated["ok"])
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 10.0, "held": 0.0})

    def test_completion_releases_held_without_crediting_wallet(self):
        created = bot.create_order_atomic(self.uid, self._order(2.0), "complete-order")
        no = created["order"]["no"]
        all_orders = self._list("topreach:all_orders")
        pending = self._list("topreach:pending_orders")
        all_orders[0]["status"] = "processing"
        pending[0]["status"] = "processing"
        self.client.set("topreach:all_orders", json.dumps(all_orders))
        self.client.set("topreach:pending_orders", json.dumps(pending))
        result = bot.settle_order_atomic(no, "completed", actual_cost=50.0)
        self.assertTrue(result["ok"])
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 8.0, "held": 0.0})
        self.assertEqual(self._list("topreach:pending_orders"), [])
        self.assertEqual(result["order"]["profit"], round(result["order"]["total"] - 50.0, 2))

    def test_supplier_order_cannot_be_refunded_before_confirmed_cancellation(self):
        created = bot.create_order_atomic(
            self.uid,
            self._order(1.0, supplier="smmxserver", supplier_order_id="provider-123",
                        supplier_status="In progress", status="processing"),
            "supplier-order",
        )
        no = created["order"]["no"]
        blocked = bot.settle_order_atomic(no, "refunded", reason="test")
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["code"], "supplier_order_not_cancelled")
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 9.0, "held": 1.0})

        orders = self._list("topreach:all_orders")
        orders[0]["supplier_status"] = "Canceled"
        self.client.set("topreach:all_orders", json.dumps(orders))
        allowed = bot.settle_order_atomic(no, "refunded", reason="provider_cancelled")
        self.assertTrue(allowed["ok"])
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 10.0, "held": 0.0})

    def test_supplier_order_id_and_pending_status_are_attached_atomically(self):
        created = bot.create_order_atomic(
            self.uid,
            self._order(1.0, supplier="smmxserver", status="pending"),
            "attach-supplier-order",
        )
        no = created["order"]["no"]
        attached = bot.update_supplier_submission_atomic(
            no, self.uid, "attached", supplier_order_id="provider-456", actual_cost=12.5
        )
        self.assertTrue(attached["ok"])
        all_order = self._list("topreach:all_orders")[0]
        pending_order = self._list("topreach:pending_orders")[0]
        for row in (all_order, pending_order):
            self.assertEqual(row["status"], "processing")
            self.assertEqual(row["supplier_order_id"], "provider-456")
            self.assertEqual(row["actual_cost"], 12.5)

        duplicate = bot.update_supplier_submission_atomic(
            no, self.uid, "attached", supplier_order_id="provider-456", actual_cost=12.5
        )
        self.assertTrue(duplicate["ok"])
        self.assertTrue(duplicate["duplicate"])
        conflict = bot.update_supplier_submission_atomic(
            no, self.uid, "attached", supplier_order_id="different-provider-id"
        )
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["code"], "supplier_id_conflict")

    def test_ambiguous_supplier_submission_updates_both_order_queues(self):
        created = bot.create_order_atomic(
            self.uid,
            self._order(1.0, supplier="smmxserver", status="pending"),
            "mark-uncertain",
        )
        no = created["order"]["no"]
        result = bot.update_supplier_submission_atomic(no, self.uid, "uncertain", error="timeout")
        self.assertTrue(result["ok"])
        for row in (self._list("topreach:all_orders")[0], self._list("topreach:pending_orders")[0]):
            self.assertEqual(row["status"], "waiting_supplier")
            self.assertEqual(row["api_error"], "timeout")
            self.assertFalse(row.get("supplier_order_id"))

    def test_smmxserver_processing_without_supplier_id_cannot_be_refunded(self):
        created = bot.create_order_atomic(
            self.uid, self._order(1.0, supplier="smmxserver"), "stale-processing-refund"
        )
        no = created["order"]["no"]
        # Simulate a stale/corrupt processing record without a confirmed provider ID.
        for key in ("topreach:all_orders", "topreach:pending_orders"):
            rows = self._list(key)
            rows[0]["status"] = "processing"
            self.client.set(key, json.dumps(rows))
        blocked = bot.settle_order_atomic(no, "refunded", reason="test")
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["code"], "supplier_submission_ambiguous")
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 9.0)
        self.assertEqual(self._user()["wallets"]["USD"]["held"], 1.0)
        self.assertEqual(self._list("topreach:all_orders")[0]["status"], "processing")

    def test_ambiguous_supplier_submission_cannot_be_refunded(self):
        created = bot.create_order_atomic(
            self.uid,
            self._order(1.0, supplier="smmxserver", supplier_order_id="",
                        status="waiting_supplier"),
            "ambiguous-order",
        )
        no = created["order"]["no"]
        result = bot.settle_order_atomic(no, "refunded", reason="test")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "supplier_submission_ambiguous")
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 9.0, "held": 1.0})

    def test_topup_reference_is_unique_and_approval_credits_once(self):
        topup = {
            "uid": self.uid,
            "amount": 4.25,
            "currency": "USD",
            "method": "Binance",
            "proof": "Transfer receipt confirmed",
            "status": "pending",
        }
        created = bot.create_topup_atomic(topup, "binance:first", "binance:test-tx-12345678")
        self.assertTrue(created["ok"])
        duplicate = bot.create_topup_atomic(
            dict(topup, amount=9.0), "binance:second", "binance:test-tx-12345678"
        )
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["code"], "duplicate_reference")

        no = created["topup"]["no"]
        approved = bot.process_topup_admin(no, "done")
        self.assertTrue(approved["ok"])
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 14.25)
        self.assertEqual(self._user()["wallets"]["USD"]["held"], 0.0)
        self.assertEqual(self._list("topreach:pending_topup"), [])
        self.assertEqual(self._list("topreach:all_topups")[0]["status"], "done")

        repeated = bot.process_topup_admin(no, "done")
        self.assertFalse(repeated["ok"])
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 14.25)

    def test_topup_retry_ignores_created_at_timestamp(self):
        topup = {
            "uid": self.uid, "amount": 2.50, "currency": "USD",
            "method": "Binance", "network": "TestNet",
            "transaction_id": "test-tx-retry-time-123", "status": "pending",
            "created_at": 1000,
        }
        first = bot.create_topup_atomic(topup, "retry-time-key", "binance:retry-time")
        self.assertTrue(first["ok"])
        retried = bot.create_topup_atomic(
            dict(topup, created_at=2000), "retry-time-key", "binance:retry-time"
        )
        self.assertTrue(retried["ok"])
        self.assertTrue(retried.get("duplicate"))
        self.assertEqual(retried["topup"]["no"], first["topup"]["no"])
        self.assertEqual(len(self._list("topreach:pending_topup")), 1)

    def test_topup_idempotency_key_reuse_with_different_payload_is_rejected(self):
        topup = {
            "uid": self.uid,
            "amount": 4.25,
            "currency": "USD",
            "method": "Binance",
            "network": "TestNet",
            "transaction_id": "test-tx-idem-12345678",
            "status": "pending",
        }
        first = bot.create_topup_atomic(topup, "same-idempotency-key", "binance:idem-original")
        self.assertTrue(first["ok"])
        repeated = bot.create_topup_atomic(
            dict(topup, amount=9.75), "same-idempotency-key", "binance:idem-original"
        )
        self.assertFalse(repeated["ok"])
        self.assertEqual(repeated["code"], "idempotency_conflict")
        self.assertEqual(len(self._list("topreach:pending_topup")), 1)
        self.assertEqual(self._list("topreach:pending_topup")[0]["amount"], 4.25)

    def test_topup_rejects_fractional_precision_beyond_cents(self):
        topup = {
            "uid": self.uid,
            "amount": 1.001,
            "currency": "USD",
            "method": "Binance",
            "network": "TestNet",
            "transaction_id": "test-tx-precision-123",
            "status": "pending",
        }
        result = bot.create_topup_atomic(topup, "precision-check", "binance:precision-check")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "invalid_amount_precision")
        self.assertEqual(self._list("topreach:pending_topup"), [])
        self.assertEqual(self._list("topreach:all_topups"), [])


    def test_topup_approval_requires_verified_matching_wallet_currency(self):
        topup = {
            "uid": self.uid, "amount": 3.0, "currency": "USD",
            "method": "Binance", "proof": "Manual payment proof for test",
            "status": "pending",
        }
        created = bot.create_topup_atomic(topup, "binance:unverified", "binance:test-tx-unverified-123")
        no = created["topup"]["no"]

        user = self._user()
        user["wallet_country_verified"] = False
        self.client.set(f"topreach:user:{self.uid}", json.dumps(user))
        result = bot.process_topup_admin(no, "done")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "wallet_country_or_currency_unverified")
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 10.0)
        self.assertEqual(self._list("topreach:pending_topup")[0]["status"], "pending")

    def test_topup_approval_rejects_currency_mismatch(self):
        topup = {
            "uid": self.uid, "amount": 3.0, "currency": "USD",
            "method": "Binance", "proof": "Manual payment proof for test",
            "status": "pending",
        }
        created = bot.create_topup_atomic(topup, "binance:mismatch", "binance:test-tx-currency-mismatch-123")
        no = created["topup"]["no"]

        user = self._user()
        user["wallet_currency"] = "EGP"
        self.client.set(f"topreach:user:{self.uid}", json.dumps(user))
        result = bot.process_topup_admin(no, "done")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "wallet_country_or_currency_unverified")
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 10.0)
        self.assertEqual(self._user()["wallets"]["EGP"]["available"], 0.0)
        self.assertEqual(self._list("topreach:pending_topup")[0]["status"], "pending")

    def test_binance_photo_proof_can_be_manually_approved(self):
        topup = {
            "uid": self.uid,
            "amount": 6.75,
            "currency": "USD",
            "method": "Binance",
            "proof_file_id": "telegram-photo-file-id-123456789",
            "proof_caption": "Payment completed",
            "status": "pending",
        }
        created = bot.create_topup_atomic(
            topup, "binance-photo-proof", "binance-photo-proof-unique"
        )
        self.assertTrue(created["ok"])
        approved = bot.process_topup_admin(created["topup"]["no"], "done")
        self.assertTrue(approved["ok"])
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 16.75)
        self.assertEqual(self._user()["wallets"]["USD"]["held"], 0.0)
        self.assertEqual(self._list("topreach:pending_topup"), [])
        self.assertEqual(
            self._list("topreach:all_topups")[0]["proof_file_id"],
            "telegram-photo-file-id-123456789",
        )

    def test_rejected_topup_never_credits_wallet(self):
        topup = {
            "uid": self.uid,
            "amount": 4.25,
            "currency": "USD",
            "method": "Binance",
            "proof": "Transfer receipt for manual review",
            "status": "pending",
        }
        created = bot.create_topup_atomic(topup, "binance:reject", "binance:test-tx-reject-123")
        no = created["topup"]["no"]
        rejected = bot.process_topup_admin(no, "rejected")
        self.assertTrue(rejected["ok"])
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 10.0)
        self.assertEqual(self._user()["wallets"]["USD"]["held"], 0.0)
        self.assertEqual(self._list("topreach:pending_topup"), [])
        self.assertEqual(self._list("topreach:all_topups")[0]["status"], "rejected")


    def test_supplier_status_updates_both_queues_and_preserves_missing_charge(self):
        created = bot.create_order_atomic(
            self.uid,
            self._order(1.0, supplier="smmxserver", status="pending"),
            "supplier-status-update",
        )
        no = created["order"]["no"]
        attached = bot.update_supplier_submission_atomic(
            no, self.uid, "attached", supplier_order_id="provider-status-1", actual_cost=23.75
        )
        self.assertTrue(attached["ok"])

        updated = bot.update_supplier_status_atomic(
            no, self.uid, "In progress", actual_cost=None, remains="25"
        )
        self.assertTrue(updated["ok"])
        for row in (self._list("topreach:all_orders")[0], self._list("topreach:pending_orders")[0]):
            self.assertEqual(row["supplier_status"], "In progress")
            self.assertEqual(row["actual_cost"], 23.75)
            self.assertEqual(row["supplier_remains"], "25")

        partial = bot.update_supplier_status_atomic(
            no, self.uid, "Partial", remains="10", partial_notice_sent=True
        )
        self.assertTrue(partial["ok"])
        for row in (self._list("topreach:all_orders")[0], self._list("topreach:pending_orders")[0]):
            self.assertEqual(row["supplier_status"], "Partial")
            self.assertTrue(row["partial_notice_sent"])
            self.assertEqual(row["actual_cost"], 23.75)


    def _local_cash_topup(self, method="فودافون كاش", proof="123456789", amount=75.0):
        user = self._user()
        user["wallet_country"] = "EG"
        user["wallet_country_verified"] = True
        user["wallet_currency"] = "EGP"
        self.client.set(f"topreach:user:{self.uid}", json.dumps(user))
        topup = {
            "uid": self.uid, "amount": amount, "currency": "EGP",
            "method": method, "proof": proof, "status": "pending",
        }
        return bot.create_topup_atomic(
            topup, f"local:{method}:{proof}", f"local:{method}:{proof}"
        )

    def test_vodafone_cash_approval_credits_verified_egp_wallet_once(self):
        created = self._local_cash_topup()
        self.assertTrue(created["ok"])
        no = created["topup"]["no"]

        approved = bot.process_topup_admin(no, "done")
        self.assertTrue(approved["ok"])
        self.assertEqual(self._user()["wallets"]["EGP"]["available"], 75.0)
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 10.0)
        self.assertEqual(self._list("topreach:pending_topup"), [])
        self.assertEqual(self._list("topreach:all_topups")[0]["status"], "done")

        repeated = bot.process_topup_admin(no, "done")
        self.assertFalse(repeated["ok"])
        self.assertEqual(self._user()["wallets"]["EGP"]["available"], 75.0)

    def test_etisalat_cash_rejection_does_not_credit_wallet(self):
        created = self._local_cash_topup(method="اتصالات كاش", proof="ET-123456789", amount=120.0)
        self.assertTrue(created["ok"])
        no = created["topup"]["no"]

        rejected = bot.process_topup_admin(no, "rejected")
        self.assertTrue(rejected["ok"])
        self.assertEqual(self._user()["wallets"]["EGP"]["available"], 0.0)
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 10.0)
        self.assertEqual(self._list("topreach:pending_topup"), [])
        self.assertEqual(self._list("topreach:all_topups")[0]["status"], "rejected")

    def test_local_cash_approval_rejects_missing_or_short_payment_proof(self):
        created = self._local_cash_topup(proof="1234")
        self.assertTrue(created["ok"])
        result = bot.process_topup_admin(created["topup"]["no"], "done")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "invalid_local_payment_reference")
        self.assertEqual(self._user()["wallets"]["EGP"]["available"], 0.0)
        self.assertEqual(self._list("topreach:pending_topup")[0]["status"], "pending")


    def test_smmxserver_completion_requires_confirmed_supplier_completion(self):
        created = bot.create_order_atomic(
            self.uid,
            self._order(1.0, supplier="smmxserver"),
            "supplier-completion-guard",
        )
        no = created["order"]["no"]
        attached = bot.update_supplier_submission_atomic(
            no, self.uid, "attached", supplier_order_id="provider-completion-guard"
        )
        self.assertTrue(attached["ok"])

        in_progress = bot.update_supplier_status_atomic(
            no, self.uid, "In progress", actual_cost=0.25
        )
        self.assertTrue(in_progress["ok"])
        blocked = bot.settle_order_atomic(no, "completed", actual_cost=0.25)
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["code"], "supplier_completion_unconfirmed")
        self.assertEqual(self._user()["wallets"]["USD"]["held"], 1.0)

        confirmed = bot.update_supplier_status_atomic(
            no, self.uid, "Completed", actual_cost=0.25
        )
        self.assertTrue(confirmed["ok"])
        settled = bot.settle_order_atomic(no, "completed", actual_cost=0.25)
        self.assertTrue(settled["ok"])
        self.assertEqual(self._user()["wallets"]["USD"]["held"], 0.0)
        self.assertEqual(self._list("topreach:all_orders")[0]["status"], "completed")

    def test_smmxserver_completion_rejects_missing_supplier_order_id(self):
        created = bot.create_order_atomic(
            self.uid,
            self._order(1.0, supplier="smmxserver"),
            "supplier-completion-missing-id",
        )
        no = created["order"]["no"]
        # Simulate a stale/corrupt processing row: status alone must never authorize settlement.
        for key in ("topreach:all_orders", "topreach:pending_orders"):
            rows = self._list(key)
            rows[0]["status"] = "processing"
            rows[0].pop("supplier_order_id", None)
            rows[0]["supplier_status"] = "Completed"
            self.client.set(key, json.dumps(rows))
        blocked = bot.settle_order_atomic(no, "completed", actual_cost=0.25)
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["code"], "supplier_completion_unconfirmed")
        self.assertEqual(self._user()["wallets"]["USD"]["held"], 1.0)


    def test_topup_approval_rejects_pending_and_archive_record_mismatches(self):
        for field in ("method", "network", "transaction_id", "proof", "proof_caption"):
            with self.subTest(field=field):
                self._write_user(10.0)
                topup = {
                    "uid": self.uid, "amount": 5.0, "currency": "USD",
                    "method": "Binance", "network": "BEP20",
                    "transaction_id": f"mismatch-{field}-transaction-123",
                    "proof": "original-proof", "status": "pending",
                }
                created = bot.create_topup_atomic(
                    topup, f"mismatch-idem-{field}", f"mismatch-ref-{field}"
                )
                self.assertTrue(created["ok"])
                rows = self._list("topreach:all_topups")
                rows[0][field] = "tampered-value"
                self.client.set("topreach:all_topups", json.dumps(rows))

                result = bot.process_topup_admin(created["topup"]["no"], "done")
                self.assertFalse(result["ok"])
                self.assertEqual(result["code"], "topup_records_mismatch")
                self.assertEqual(self._user()["wallets"]["USD"]["available"], 10.0)
                self.assertEqual(self._list("topreach:pending_topup")[0]["status"], "pending")

    def test_binance_manual_proof_approves_without_network_or_transaction_id(self):
        topup = {
            "uid": self.uid, "amount": 5.0, "currency": "USD",
            "method": "Binance", "proof": "Transfer receipt reference",
            "status": "pending",
        }
        created = bot.create_topup_atomic(topup, "binance-proof-only", "binance-proof-only-ref")
        self.assertTrue(created["ok"])
        result = bot.process_topup_admin(created["topup"]["no"], "done")
        self.assertTrue(result["ok"])
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 15.0)
        self.assertEqual(self._list("topreach:pending_topup"), [])

    def test_binance_approval_rejects_missing_manual_proof(self):
        topup = {
            "uid": self.uid, "amount": 5.0, "currency": "USD",
            "method": "Binance", "status": "pending",
        }
        created = bot.create_topup_atomic(topup, "binance-no-proof", "binance-no-proof-ref")
        self.assertTrue(created["ok"])
        result = bot.process_topup_admin(created["topup"]["no"], "done")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "invalid_binance_proof")
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 10.0)
        self.assertEqual(self._list("topreach:pending_topup")[0]["status"], "pending")


    def test_topup_creation_is_idempotent_and_rejects_changed_payload(self):
        topup = {
            "uid": self.uid, "amount": 5.0, "currency": "USD",
            "method": "Binance", "network": "BEP20",
            "transaction_id": "same-reference-transaction-123",
            "status": "pending",
        }
        first = bot.create_topup_atomic(topup, "binance-idem-key", "binance-unique-ref")
        self.assertTrue(first["ok"])
        duplicate = bot.create_topup_atomic(topup, "binance-idem-key", "binance-unique-ref")
        self.assertTrue(duplicate["ok"])
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(len(self._list("topreach:pending_topup")), 1)
        self.assertEqual(len(self._list("topreach:all_topups")), 1)

        changed = dict(topup, amount=6.0)
        conflict = bot.create_topup_atomic(changed, "binance-idem-key", "binance-unique-ref")
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["code"], "idempotency_conflict")
        self.assertEqual(len(self._list("topreach:pending_topup")), 1)

    def test_topup_creation_rejects_reused_payment_reference(self):
        first = {
            "uid": self.uid, "amount": 5.0, "currency": "USD",
            "method": "Binance", "network": "BEP20",
            "transaction_id": "unique-payment-reference-123",
            "status": "pending",
        }
        created = bot.create_topup_atomic(first, "first-idem", "same-payment-reference")
        self.assertTrue(created["ok"])
        second = dict(first, transaction_id="different-payment-reference-456")
        duplicate = bot.create_topup_atomic(second, "second-idem", "same-payment-reference")
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["code"], "duplicate_reference")
        self.assertEqual(len(self._list("topreach:pending_topup")), 1)

    def test_local_cash_topup_cannot_be_approved_in_usd_wallet(self):
        self._write_user(10.0)
        topup = {
            "uid": self.uid, "amount": 50.0, "currency": "USD",
            "method": "فودافون كاش", "proof": "LOCAL-123456",
            "status": "pending",
        }
        created = bot.create_topup_atomic(topup, "local-usd-idem", "local-usd-ref")
        self.assertTrue(created["ok"])
        result = bot.process_topup_admin(created["topup"]["no"], "done")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "invalid_local_payment_reference")
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 10.0)
        self.assertEqual(self._list("topreach:pending_topup")[0]["status"], "pending")


    def test_telegram_photo_update_creates_manual_binance_topup_and_notifies_admin(self):
        bot.save_state(self.uid, {
            "step": "binance_proof",
            "amount": 6.75,
            "currency": "USD",
        })
        with patch.object(bot, "check_rate", return_value=True), \
             unittest.mock.patch.object(bot, "send") as send, \
             unittest.mock.patch.object(bot, "tg") as tg:
            bot.handle({
                "message": {
                    "from": {"id": int(self.uid)},
                    "chat": {"id": int(self.uid)},
                    "photo": [{"file_id": "telegram-photo-proof-file-id-123"}],
                    "caption": "Binance transfer receipt",
                }
            })

        pending = self._list("topreach:pending_topup")
        self.assertEqual(len(pending), 1)
        topup = pending[0]
        self.assertEqual(topup["method"], "Binance")
        self.assertEqual(topup["proof_file_id"], "telegram-photo-proof-file-id-123")
        self.assertEqual(topup["proof_caption"], "Binance transfer receipt")
        self.assertEqual(topup["amount"], 6.75)
        self.assertEqual(topup["currency"], "USD")
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 10.0)
        self.assertEqual(self._user()["wallets"]["USD"]["held"], 0.0)
        tg.assert_any_call(
            "sendPhoto",
            ANY,
        )
        photo_call = next(call for call in tg.call_args_list if call.args[0] == "sendPhoto")
        self.assertEqual(str(photo_call.args[1]["chat_id"]), str(bot.ADMIN_ID))
        self.assertEqual(photo_call.args[1]["photo"], "telegram-photo-proof-file-id-123")
        self.assertIn("راجع الصورة", photo_call.args[1]["caption"])

        approved = bot.process_topup_admin(topup["no"], "done")
        self.assertTrue(approved["ok"])
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 16.75)
        self.assertEqual(self._list("topreach:pending_topup"), [])

    def test_legacy_binance_text_proof_does_not_create_manual_topup(self):
        # New Binance deposits must use a verified Order ID, not a free-text receipt.
        bot.save_state(self.uid, {
            "step": "binance_proof",
            "amount": 4.50,
            "currency": "USD",
        })
        with patch.object(bot, "send") as send:
            bot.handle_text(self.uid, self.uid, "Binance transfer completed, receipt reference ABC123")

        self.assertEqual(self._list("topreach:pending_topup"), [])
        self.assertEqual(self._user()["wallets"]["USD"]["available"], 10.0)
        self.assertFalse(any(str(call.args[0]) == str(bot.ADMIN_ID) for call in send.call_args_list))

    def test_legacy_wallet_migration_reloads_after_compare_and_set_conflict(self):
        legacy = {
            "id": self.uid,
            "topup": 10.0,
            "held": 0.0,
            "orders": [],
            "earnings": {"EGP": 22.5, "USD": 1.25},
            "earnings_held": {"EGP": 0.0, "USD": 0.0},
            "_record_version": 0,
        }
        key = f"topreach:user:{self.uid}"
        self.client.set(key, json.dumps(legacy))
        bot.MEM.pop(key, None)
        bot.MEM_TS.pop(key, None)
        original_save_user = bot.save_user
        calls = {"count": 0}

        def simulate_concurrent_wallet_update(user):
            calls["count"] += 1
            if calls["count"] == 1:
                latest = json.loads(self.client.get(key))
                latest["topup"] = 15.0
                latest["_record_version"] = 1
                self.client.set(key, json.dumps(latest))
                raise ValueError("User record changed concurrently; reload before retrying.")
            return original_save_user(user)

        with patch.object(bot, "save_user", side_effect=simulate_concurrent_wallet_update):
            migrated = bot.get_user(self.uid)

        self.assertEqual(calls["count"], 2)
        self.assertEqual(migrated["wallets"]["EGP"]["available"], 15.0)
        self.assertEqual(migrated["earnings"]["EGP"], 22.5)
        self.assertEqual(migrated["earnings"]["USD"], 1.25)
        self.assertEqual(migrated["_record_version"], 2)
        stored = json.loads(self.client.get(key))
        self.assertEqual(stored["wallets"]["EGP"]["available"], 15.0)
        self.assertEqual(stored["_record_version"], 2)

    def test_storefront_wipe_refuses_to_orphan_open_orders(self):
        self.client.set("topreach:services", json.dumps([{"id": "1"}]))
        self.client.set("topreach:pending_orders", json.dumps([{
            "no": 9, "uid": self.uid, "status": "pending",
            "wallet_currency": "USD", "wallet_total": 1.0,
        }]))
        self.client.set("topreach:all_orders", json.dumps([{
            "no": 9, "uid": self.uid, "status": "pending",
            "wallet_currency": "USD", "wallet_total": 1.0,
        }]))
        with self.assertRaises(RuntimeError):
            bot.wipe_all()
        self.assertEqual(self._list("topreach:services"), [{"id": "1"}])
        self.assertEqual(len(self._list("topreach:pending_orders")), 1)
        self.assertEqual(len(self._list("topreach:all_orders")), 1)

    def test_storefront_wipe_preserves_wallet_related_financial_history(self):
        self.client.set("topreach:services", json.dumps([{"id": "1"}]))
        self.client.set("topreach:custom_plats", json.dumps({"Instagram": "📸"}))
        self.client.set("topreach:hidden_plats", json.dumps(["Instagram"]))
        self.client.set("topreach:hidden_subs", json.dumps(["Instagram|Likes"]))
        self.client.set("topreach:deleted_plats", json.dumps(["OldPlatform"]))
        completed_order = {"no": 8, "uid": self.uid, "status": "completed", "total": 1.0}
        pending_topup = {"no": 7, "uid": self.uid, "status": "pending", "amount": 2.0}
        self.client.set("topreach:pending_orders", "[]")
        self.client.set("topreach:all_orders", json.dumps([completed_order]))
        self.client.set("topreach:pending_topup", json.dumps([pending_topup]))
        self.client.set("topreach:all_topups", json.dumps([pending_topup]))
        self.client.set("topreach:counter", "99")

        bot.wipe_all()

        self.assertEqual(self._list("topreach:services"), [])
        self.assertEqual(self._list("topreach:custom_plats"), {})
        self.assertEqual(self._list("topreach:hidden_plats"), [])
        self.assertEqual(self._list("topreach:hidden_subs"), [])
        self.assertEqual(self._list("topreach:deleted_plats"), [])
        self.assertEqual(self._list("topreach:all_orders"), [completed_order])
        self.assertEqual(self._list("topreach:pending_topup"), [pending_topup])
        self.assertEqual(self._list("topreach:all_topups"), [pending_topup])
        self.assertEqual(int(self.client.get("topreach:counter")), 99)


if __name__ == "__main__":
    unittest.main()
