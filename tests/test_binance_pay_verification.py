import unittest
from unittest.mock import patch

from api import index as bot


class BinancePayVerificationTests(unittest.TestCase):
    def _row(self, **overrides):
        row = {
            "orderId": "471905606252462080",
            "orderType": "C2C",
            "transactionId": "P_A26BPXM4MXS71114",
            "amount": "1.78000000",
            "currency": "USDT",
            "payerInfo": {"name": "Sender"},
            "receiverInfo": {"binanceId": "443417596"},
        }
        row.update(overrides)
        return row

    @patch.object(bot, "binance_pay_signed_history")
    def test_matches_order_id_not_transaction_id(self, history):
        history.return_value = [self._row()]
        result = bot.verify_binance_pay_order("471905606252462080", 1.78, "443417596")
        self.assertTrue(result["ok"])
        self.assertEqual(result["transaction_id"], "P_A26BPXM4MXS71114")

    @patch.object(bot, "binance_pay_signed_history")
    def test_rejects_transaction_id_as_customer_order_id(self, history):
        history.return_value = [self._row()]
        result = bot.verify_binance_pay_order("P_A26BPXM4MXS71114", 1.78, "443417596")
        self.assertFalse(result["ok"])

    @patch.object(bot, "binance_pay_signed_history")
    def test_rejects_outgoing_payment(self, history):
        history.return_value = [self._row(amount="-1")]
        self.assertEqual(bot.verify_binance_pay_order("471905606252462080", 1.78, "443417596")["code"], "not_incoming_usdt")

    @patch.object(bot, "binance_pay_signed_history")
    def test_rejects_wrong_receiver(self, history):
        history.return_value = [self._row(receiverInfo={"binanceId": "999999"})]
        self.assertEqual(bot.verify_binance_pay_order("471905606252462080", 1.78, "443417596")["code"], "wrong_receiver")

    @patch.object(bot, "binance_pay_signed_history")
    def test_rejects_amount_mismatch(self, history):
        history.return_value = [self._row()]
        self.assertEqual(bot.verify_binance_pay_order("471905606252462080", 2.00, "443417596")["code"], "amount_mismatch")

    @patch.object(bot, "binance_pay_signed_history")
    def test_rejects_unsupported_order_type(self, history):
        history.return_value = [self._row(orderType="PAY_REFUND")]
        self.assertEqual(bot.verify_binance_pay_order("471905606252462080", 1.78, "443417596")["code"], "unsupported_order_type")

    @patch.object(bot, "binance_pay_signed_history")
    def test_api_failure_never_approves(self, history):
        history.side_effect = TimeoutError()
        self.assertEqual(bot.verify_binance_pay_order("471905606252462080", 1.78, "443417596")["code"], "binance_unavailable")


if __name__ == "__main__":
    unittest.main()
