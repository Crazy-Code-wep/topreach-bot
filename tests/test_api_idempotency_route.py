import json
import os
import unittest
from unittest.mock import patch

import redis as redis_lib

from api import index as bot


class UpstashCompatibleRedis:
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


class ApiIdempotencyRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = redis_lib.Redis.from_url(
            os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6379/0"),
            decode_responses=False,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        cls.client.ping()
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
        self.uid = "900002"
        self.user = {
            "id": self.uid,
            "wallet_schema_version": 1,
            "wallets": {
                "EGP": {"available": 0.0, "held": 0.0},
                "USD": {"available": 10.0, "held": 0.0},
            },
            "wallet_country": "US",
            "wallet_country_verified": True,
            "wallet_currency": "USD",
            "topup": 0.0,
            "held": 0.0,
            "_record_version": 0,
            "orders": [],
        }
        self.client.set(f"topreach:user:{self.uid}", json.dumps(self.user))
        self.client.set("topreach:users", json.dumps([self.uid]))
        self.client.set("topreach:pending_orders", "[]")
        self.client.set("topreach:all_orders", "[]")
        self.client.set("topreach:counter", "0")
        self.client.set("topreach:supplier:smmxserver", json.dumps({
            "usd_egp_auto": True,
            "usd_egp_market_rate": 50.0,
            "usd_egp": 52.0,
        }))
        bot.MEM.clear()
        bot.MEM_TS.clear()
        self.service = {
            "id": "1",
            "name": "Test followers",
            "cost": 10.0,
            "price": 13.0,
            "min": 100,
            "max": 100000,
            "hidden": False,
            "supplier": "manual",
        }
        self.app = bot.app.test_client()
        self.patches = [
            patch.object(bot, "api_user_by_key", return_value=(self.uid, self.user)),
            patch.object(bot, "get_services", return_value=[self.service]),
            patch.object(bot, "send"),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def _request(self, quantity=1000, header="api-retry-001", payload_ref=None):
        payload = {
            "action": "add",
            "service": "1",
            "link": "https://example.com/profile",
            "quantity": quantity,
        }
        if payload_ref is not None:
            payload["client_order_id"] = payload_ref
        return self.app.post(
            "/api/v2",
            json=payload,
            headers={"Authorization": "Bearer test-api-key", "Idempotency-Key": header},
        )

    def _user(self):
        return json.loads(self.client.get(f"topreach:user:{self.uid}"))

    def _orders(self):
        raw = self.client.get("topreach:all_orders")
        return json.loads(raw) if raw else []

    def test_http_idempotency_header_returns_same_order_without_second_debit(self):
        first = self._request()
        self.assertEqual(first.status_code, 200)
        first_body = first.get_json()
        self.assertNotIn("duplicate", first_body)

        retry = self._request()
        self.assertEqual(retry.status_code, 200)
        retry_body = retry.get_json()
        self.assertTrue(retry_body["duplicate"])
        self.assertEqual(retry_body["order"], first_body["order"])
        self.assertEqual(len(self._orders()), 1)
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 9.75, "held": 0.25})

    def test_http_idempotency_header_rejects_same_key_with_changed_payload(self):
        first = self._request(quantity=1000)
        self.assertEqual(first.status_code, 200)

        changed = self._request(quantity=2000)
        self.assertEqual(changed.status_code, 503)
        self.assertEqual(len(self._orders()), 1)
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 9.75, "held": 0.25})

    def test_http_header_and_payload_references_must_match(self):
        response = self._request(header="header-ref", payload_ref="body-ref")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self._orders(), [])
        self.assertEqual(self._user()["wallets"]["USD"], {"available": 10.0, "held": 0.0})


if __name__ == "__main__":
    unittest.main()
