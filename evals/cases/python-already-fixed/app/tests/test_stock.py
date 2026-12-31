import unittest

from stock.app import App


class StockTest(unittest.TestCase):
    def test_the_stock_has_a_worth(self):
        app = App()
        app.handle("POST", "/api/stock", {"name": "Tea", "count": 3, "price": 300})
        app.handle("POST", "/api/stock", {"name": "Mug", "count": 1})
        self.assertEqual(app.handle("GET", "/api/stock/worth"), (200, {"items": 2, "worth": 900}))
