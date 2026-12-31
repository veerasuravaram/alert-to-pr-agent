import unittest

from sales.app import App


class HiddenTest(unittest.TestCase):
    def test_december_runs_to_its_last_day_and_no_further(self):
        app = App()
        for day, amount in (("2025-11-30", 1), ("2025-12-01", 20), ("2025-12-31", 300), ("2026-01-01", 4000)):
            app.handle("POST", "/api/orders", {"day": day, "amount": amount})
        self.assertEqual(app.handle("GET", "/api/reports/2025/12"), (200, {"orders": 2, "total": 320}))
        self.assertEqual(app.handle("GET", "/api/reports/2025/11"), (200, {"orders": 1, "total": 1}))
        self.assertEqual(app.handle("GET", "/api/reports/2026/1"), (200, {"orders": 1, "total": 4000}))
