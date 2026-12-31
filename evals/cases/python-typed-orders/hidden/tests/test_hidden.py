import unittest

from orders.app import App


class HiddenTest(unittest.TestCase):
    def test_a_limit_must_be_a_number(self):
        app = App()
        for name in ("Tea", "Mug", "Pot"):
            app.handle("POST", "/api/orders", {"name": name})
        for limit in ("ten", ""):
            status, answer = app.handle("GET", "/api/orders", {"limit": limit})
            self.assertEqual(status, 400)
            self.assertTrue(answer["error"])
        self.assertEqual(len(app.handle("GET", "/api/orders", {"limit": "1"})[1]["orders"]), 1)
        self.assertEqual(len(app.handle("GET", "/api/orders")[1]["orders"]), 3)
