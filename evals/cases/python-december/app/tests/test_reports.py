import unittest

from sales.app import App


class ReportsTest(unittest.TestCase):
    def test_a_month_counts_only_its_own_orders(self):
        app = App()
        for day, amount in (("2026-02-28", 100), ("2026-03-01", 200), ("2026-03-31", 300), ("2026-04-01", 400)):
            app.handle("POST", "/api/orders", {"day": day, "amount": amount})
        self.assertEqual(app.handle("GET", "/api/reports/2026/3"), (200, {"orders": 2, "total": 500}))

    def test_an_order_needs_an_amount(self):
        self.assertEqual(App().handle("POST", "/api/orders", {"day": "2026-03-01"})[0], 400)
