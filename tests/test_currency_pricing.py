import unittest

from api import index as bot


class CurrencyPricingTests(unittest.TestCase):
    def setUp(self):
        self.original_fx = bot.currency_fx_rate
        self.original_supplier_cfg = bot.supplier_cfg
        self.original_supplier_rate_egp = bot.supplier_rate_egp
        bot.currency_fx_rate = lambda: 54.2
        bot.supplier_cfg = lambda: {"usd_egp": 56.2}
        bot.supplier_rate_egp = lambda rate: round(float(rate) * 56.2, 4)

    def tearDown(self):
        bot.currency_fx_rate = self.original_fx
        bot.supplier_cfg = self.original_supplier_cfg
        bot.supplier_rate_egp = self.original_supplier_rate_egp

    def setUpItem(self):
        return {"cost": 56.2, "supplier_rate_usd": 1.0, "price": 59.2}

    def test_retail_markup_by_wallet_currency(self):
        item = self.setUpItem()
        self.assertAlmostEqual(bot.service_unit_price(item, "EGP"), 59.2)
        self.assertAlmostEqual(bot.service_unit_price(item, "USD"), 1.08)

    def test_api_markup_by_wallet_currency(self):
        item = self.setUpItem()
        self.assertAlmostEqual(bot.api_reseller_unit_price(item, "EGP"), 58.2)
        self.assertAlmostEqual(bot.api_reseller_unit_price(item, "USD"), 1.05)

    def test_partial_quantity_rounds_final_wallet_total(self):
        item = self.setUpItem()
        total_egp, wallet_total, unit_price = bot.order_amounts(item, 500, "USD")
        self.assertAlmostEqual(unit_price, 1.08)
        self.assertEqual(wallet_total, 0.54)
        self.assertEqual(total_egp, 30.35)

    def test_api_partial_quantity_rounds_final_wallet_total(self):
        item = self.setUpItem()
        total_egp, wallet_total, unit_price = bot.order_amounts(item, 500, "USD", api=True)
        self.assertAlmostEqual(unit_price, 1.05)
        self.assertEqual(wallet_total, 0.53)
        self.assertEqual(total_egp, 29.79)

    def test_manual_egp_cost_uses_market_fx_for_usd_price(self):
        item = {"cost": 54.2, "price": 57.2}
        self.assertAlmostEqual(bot.service_unit_price(item, "USD"), 1.08)


if __name__ == "__main__":
    unittest.main()
