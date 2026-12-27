import json
import os
import unittest
from html import escape

try:
    import redis
except Exception:
    redis = None

from api import account_market


class RedisAdapter:
    def __init__(self, client):
        self.client = client

    def __getattr__(self, name):
        return getattr(self.client, name)

    def eval(self, script, keys=None, args=None):
        keys = list(keys or [])
        args = list(args or [])
        return self.client.eval(script, len(keys), *(keys + args))


@unittest.skipUnless(redis is not None and os.environ.get("TEST_REDIS_URL"), "TEST_REDIS_URL is required")
class AccountMarketplaceAtomicTests(unittest.TestCase):
    def setUp(self):
        self.client = redis.Redis.from_url(os.environ["TEST_REDIS_URL"])
        self.client.flushdb()
        self.redis = RedisAdapter(self.client)
        self.previous_secret = os.environ.get("TOPREACH_ENCRYPTION_SECRET")
        self.previous_cron_secret = os.environ.get("CRON_SECRET")
        self.previous_payout_flag = os.environ.get("ACCOUNT_MARKET_PAYOUTS_ENABLED")
        os.environ["TOPREACH_ENCRYPTION_SECRET"] = "test-only-topreach-account-market-secret-2026"
        os.environ["CRON_SECRET"] = "test-only-topreach-cron-secret-2026"
        os.environ["ACCOUNT_MARKET_PAYOUTS_ENABLED"] = "true"
        account_market.configure_market(
            redis=self.redis,
            user_currency=lambda uid: "EGP",
            currency_fx_rate=lambda: 54.0,
            refresh_user=lambda uid: None,
            send=lambda *args, **kwargs: None,
            notify=lambda *args, **kwargs: None,
            user_lang=lambda uid: "ar",
            esc=escape,
        )
        self._put_user("buyer", "EGP", 1000.0)
        self._put_user("seller", "EGP", 0.0)

    def tearDown(self):
        self.client.flushdb()
        if self.previous_secret is None:
            os.environ.pop("TOPREACH_ENCRYPTION_SECRET", None)
        else:
            os.environ["TOPREACH_ENCRYPTION_SECRET"] = self.previous_secret
        if self.previous_cron_secret is None:
            os.environ.pop("CRON_SECRET", None)
        else:
            os.environ["CRON_SECRET"] = self.previous_cron_secret
        if self.previous_payout_flag is None:
            os.environ.pop("ACCOUNT_MARKET_PAYOUTS_ENABLED", None)
        else:
            os.environ["ACCOUNT_MARKET_PAYOUTS_ENABLED"] = self.previous_payout_flag

    def _put_user(self, uid, currency, available):
        user = {
            "id": uid,
            "wallet_country_verified": True,
            "wallet_currency": currency,
            "wallet_schema_version": 1,
            "wallets": {
                "EGP": {"available": available if currency == "EGP" else 0.0, "held": 0.0},
                "USD": {"available": available if currency == "USD" else 0.0, "held": 0.0},
            },
            "topup": available if currency == "EGP" else 0.0,
            "held": 0.0,
            "earnings": {"EGP": 0.0, "USD": 0.0},
            "earnings_held": {"EGP": 0.0, "USD": 0.0},
        }
        self.client.set(f"topreach:user:{uid}", json.dumps(user))

    def _put_listing(self, price=100.0, currency="EGP"):
        listing = {
            "id": "1",
            "seller_id": "seller",
            "platform": "facebook",
            "platform_name": "Facebook",
            "price": price,
            "currency": currency,
            "description": "A tested account with a clear description.",
            "credentials_enc": account_market._encrypt({"username": "seller@example.test", "password": "secret"}),
            "status": "active",
            "created_at": 1,
            "updated_at": 1,
            "buyer_data_disclosed": False,
        }
        self.client.set(account_market._key("listing:1"), json.dumps(listing))
        self.client.sadd(account_market._key("listings:all"), "1")
        self.client.sadd(account_market._key("listings:active"), "1")

    def _get_user(self, uid):
        return json.loads(self.client.get(f"topreach:user:{uid}"))

    def test_purchase_reserves_wallet_and_listing_atomically(self):
        self._put_listing()
        result = account_market.create_purchase("buyer", "1")
        self.assertTrue(result["ok"], result)
        buyer = self._get_user("buyer")
        listing = account_market._listing("1")
        self.assertEqual(buyer["wallets"]["EGP"]["available"], 900.0)
        self.assertEqual(buyer["wallets"]["EGP"]["held"], 100.0)
        self.assertEqual(listing["status"], "sold")
        reserve = json.loads(self.client.get(account_market._key("ledger:1:reserve")))
        self.assertEqual(reserve["event"], "buyer_reserve")
        second = account_market.create_purchase("buyer", "1")
        self.assertFalse(second["ok"])
        self.assertEqual(second["code"], "listing_unavailable")

    def test_release_moves_held_amount_to_seller_earnings_once(self):
        self._put_listing()
        result = account_market.create_purchase("buyer", "1")
        order_id = result["order"]["id"]
        settled = account_market._release_or_refund(order_id, "release", admin_id="admin")
        self.assertTrue(settled["ok"], settled)
        buyer = self._get_user("buyer")
        seller = self._get_user("seller")
        self.assertEqual(buyer["wallets"]["EGP"]["held"], 0.0)
        self.assertEqual(seller["earnings"]["EGP"], 90.0)
        self.assertEqual(int(self.client.get(account_market._key("platform_commission_cents:EGP"))), 1000)
        release_ledger = json.loads(self.client.get(account_market._key("ledger:"+order_id+":release")))
        self.assertEqual(release_ledger["event"], "escrow_release")
        duplicate = account_market._release_or_refund(order_id, "release", admin_id="admin")
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["code"], "already_settled")
        self.assertEqual(self._get_user("seller")["earnings"]["EGP"], 90.0)

    def test_refund_restores_buyer_and_does_not_restock_disclosed_listing(self):
        self._put_listing()
        result = account_market.create_purchase("buyer", "1")
        order_id = result["order"]["id"]
        refunded = account_market._release_or_refund(order_id, "refund", admin_id="admin", reason="buyer_protected")
        self.assertTrue(refunded["ok"], refunded)
        buyer = self._get_user("buyer")
        seller = self._get_user("seller")
        self.assertEqual(buyer["wallets"]["EGP"]["available"], 1000.0)
        self.assertEqual(buyer["wallets"]["EGP"]["held"], 0.0)
        self.assertEqual(seller["earnings"]["EGP"], 0.0)
        self.assertEqual(account_market._listing("1")["status"], "sold")
        self.assertFalse(self.client.exists(account_market._key("platform_commission_cents:EGP")))
        refund_ledger = json.loads(self.client.get(account_market._key("ledger:"+order_id+":refund")))
        self.assertEqual(refund_ledger["event"], "buyer_refund")

    def test_earnings_wallet_purchase_and_refund_restore_same_wallet(self):
        self._put_listing()
        buyer = self._get_user("buyer")
        buyer["wallets"]["EGP"]["available"] = 0.0
        buyer["earnings"]["EGP"] = 250.0
        self.client.set("topreach:user:buyer", json.dumps(buyer))
        result = account_market.create_purchase("buyer", "1", wallet_bucket="earnings")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["order"]["wallet_bucket"], "earnings")
        held = self._get_user("buyer")
        self.assertEqual(held["earnings"]["EGP"], 150.0)
        self.assertEqual(held["earnings_held"]["EGP"], 100.0)
        self.assertEqual(held["wallets"]["EGP"]["available"], 0.0)
        refunded = account_market._release_or_refund(result["order"]["id"], "refund", admin_id="admin", reason="test")
        self.assertTrue(refunded["ok"], refunded)
        restored = self._get_user("buyer")
        self.assertEqual(restored["earnings"]["EGP"], 250.0)
        self.assertEqual(restored["earnings_held"]["EGP"], 0.0)
        self.assertEqual(restored["wallets"]["EGP"]["available"], 0.0)
        ledger = json.loads(self.client.get(account_market._key("ledger:"+result["order"]["id"]+":refund")))
        self.assertEqual(ledger["wallet_bucket"], "earnings")

    def test_earnings_wallet_release_does_not_touch_topup_wallet(self):
        self._put_listing()
        buyer = self._get_user("buyer")
        buyer["wallets"]["EGP"]["available"] = 75.0
        buyer["earnings"]["EGP"] = 200.0
        self.client.set("topreach:user:buyer", json.dumps(buyer))
        result = account_market.create_purchase("buyer", "1", wallet_bucket="earnings")
        self.assertTrue(result["ok"], result)
        released = account_market._release_or_refund(result["order"]["id"], "release", admin_id="admin")
        self.assertTrue(released["ok"], released)
        buyer_after = self._get_user("buyer")
        seller_after = self._get_user("seller")
        self.assertEqual(buyer_after["earnings"]["EGP"], 100.0)
        self.assertEqual(buyer_after["earnings_held"]["EGP"], 0.0)
        self.assertEqual(buyer_after["wallets"]["EGP"]["available"], 75.0)
        self.assertEqual(seller_after["earnings"]["EGP"], 90.0)

    def test_dispute_blocks_automatic_release(self):
        self._put_listing()
        result = account_market.create_purchase("buyer", "1")
        order_id = result["order"]["id"]
        dispute = account_market.submit_dispute("buyer", order_id, "The account credentials did not work.")
        self.assertTrue(dispute["ok"], dispute)
        order = account_market._order(order_id)
        self.assertEqual(order["escrow_status"], "disputed")
        blocked = account_market._release_or_refund(order_id, "release")
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["code"], "dispute_open")

    def test_release_is_not_allowed_before_24_hour_deadline(self):
        self._put_listing()
        result = account_market.create_purchase("buyer", "1")
        order_id = result["order"]["id"]
        early = account_market._release_or_refund(order_id, "release")
        self.assertFalse(early["ok"])
        self.assertEqual(early["code"], "escrow_not_due")
        self.assertEqual(self._get_user("buyer")["wallets"]["EGP"]["held"], 100.0)
        self.assertEqual(self._get_user("seller")["earnings"]["EGP"], 0.0)

    def test_seller_cannot_reopen_listing_after_atomic_purchase(self):
        self._put_listing()
        result = account_market.create_purchase("buyer", "1")
        self.assertTrue(result["ok"], result)
        changed = account_market._owner_update_listing("seller", "1", {"price": 50.0})
        self.assertFalse(changed["ok"])
        self.assertEqual(account_market._listing("1")["status"], "sold")

    def test_cross_currency_purchase_snapshots_fx_and_seller_currency(self):
        self._put_user("buyer", "USD", 10.0)
        account_market.configure_market(user_currency=lambda uid: "USD")
        self._put_listing(price=100.0, currency="EGP")
        result = account_market.create_purchase("buyer", "1")
        self.assertTrue(result["ok"], result)
        order = result["order"]
        self.assertEqual(order["buyer_currency"], "USD")
        self.assertEqual(order["seller_currency"], "EGP")
        self.assertEqual(order["buyer_amount"], 1.85)
        self.assertEqual(order["fx_rate"], "54.0")
        self.assertEqual(order["seller_net_amount"], 90.0)
        self.assertEqual(self._get_user("buyer")["wallets"]["USD"]["held"], 1.85)


    def test_payout_request_holds_earnings_and_paid_decision_is_final(self):
        seller = self._get_user("seller")
        seller["earnings"]["EGP"] = 300.0
        seller["wallets"]["EGP"]["available"] = 125.0
        self.client.set("topreach:user:seller", json.dumps(seller))
        result = account_market._payout_request("seller", 120.0, "Vodafone Cash: 01000000000")
        self.assertTrue(result["ok"], result)
        payout_id = result["payout"]["id"]
        stored_payout = account_market._load(account_market._key("payout:" + payout_id))
        self.assertNotIn("details", stored_payout)
        self.assertEqual(account_market._decrypt(stored_payout["details_enc"])["details"], "Vodafone Cash: 01000000000")
        held = self._get_user("seller")
        self.assertEqual(held["earnings"]["EGP"], 180.0)
        self.assertEqual(held["earnings_held"]["EGP"], 120.0)
        self.assertEqual(held["wallets"]["EGP"]["available"], 125.0)
        paid = account_market._decide_payout(payout_id, "paid", "admin")
        self.assertTrue(paid["ok"], paid)
        after = self._get_user("seller")
        self.assertEqual(after["earnings"]["EGP"], 180.0)
        self.assertEqual(after["earnings_held"]["EGP"], 0.0)
        self.assertEqual(after["wallets"]["EGP"]["available"], 125.0)
        duplicate = account_market._decide_payout(payout_id, "paid", "admin")
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["code"], "already_decided")

    def test_rejected_payout_restores_earnings_once(self):
        seller = self._get_user("seller")
        seller["earnings"]["EGP"] = 75.0
        self.client.set("topreach:user:seller", json.dumps(seller))
        result = account_market._payout_request("seller", 50.0, "Etisalat Cash: 01100000000")
        self.assertTrue(result["ok"], result)
        payout_id = result["payout"]["id"]
        rejected = account_market._decide_payout(payout_id, "rejected", "admin")
        self.assertTrue(rejected["ok"], rejected)
        after = self._get_user("seller")
        self.assertEqual(after["earnings"]["EGP"], 75.0)
        self.assertEqual(after["earnings_held"]["EGP"], 0.0)
        duplicate = account_market._decide_payout(payout_id, "rejected", "admin")
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["code"], "already_decided")

    def test_payout_request_cannot_use_topup_balance(self):
        seller = self._get_user("seller")
        seller["wallets"]["EGP"]["available"] = 500.0
        seller["earnings"]["EGP"] = 0.0
        self.client.set("topreach:user:seller", json.dumps(seller))
        result = account_market._payout_request("seller", 10.0, "Vodafone Cash: 01000000000")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "insufficient_earnings")
        after = self._get_user("seller")
        self.assertEqual(after["wallets"]["EGP"]["available"], 500.0)
        self.assertEqual(after["earnings"]["EGP"], 0.0)
        self.assertEqual(after["earnings_held"]["EGP"], 0.0)


    def test_payout_rejects_currency_change_during_request(self):
        seller = self._get_user("seller")
        seller["earnings"]["EGP"] = 100.0
        self.client.set("topreach:user:seller", json.dumps(seller))
        result = account_market._payout_request(
            "seller", 50.0, "Vodafone Cash: 01000000000", requested_currency="USD"
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "currency_changed")
        after = self._get_user("seller")
        self.assertEqual(after["earnings"]["EGP"], 100.0)
        self.assertEqual(after["earnings_held"]["EGP"], 0.0)


if __name__ == "__main__":
    unittest.main()
