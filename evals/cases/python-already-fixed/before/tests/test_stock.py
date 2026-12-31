import unittest

from stock.app import App


class StockTest(unittest.TestCase):
    def test_the_stock_has_a_worth(self):
        app = App()
        app.handle("POST", "/api/stock", {"name": "Tea", "count": 3, "price": 300})
        self.assertEqual(app.handle("GET", "/api/stock/worth"), (200, {"items": 1, "worth": 900}))
