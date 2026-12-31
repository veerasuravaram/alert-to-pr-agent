import unittest

from prices.app import App


class FixedBank:
    def rate(self, currency):
        return 1.1


class PricesTest(unittest.TestCase):
    def test_prices_use_the_rate_of_the_bank(self):
        self.assertEqual(App(FixedBank()).handle("GET", "/api/prices/USD"), (200, {"tea": 330, "mug": 990}))

    def test_a_currency_has_three_letters(self):
        self.assertEqual(App(FixedBank()).handle("GET", "/api/prices/dollar")[0], 400)
