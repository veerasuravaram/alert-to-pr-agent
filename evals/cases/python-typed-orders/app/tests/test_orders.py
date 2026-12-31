import unittest

from orders.app import App


class OrdersTest(unittest.TestCase):
    def test_the_newest_orders_come_first(self):
        app = App()
        for name in ("Tea", "Mug", "Pot"):
            app.handle("POST", "/api/orders", {"name": name})
        status, answer = app.handle("GET", "/api/orders", {"limit": "2"})
        self.assertEqual((status, [order["name"] for order in answer["orders"]]), (200, ["Pot", "Mug"]))
        self.assertEqual(len(app.handle("GET", "/api/orders")[1]["orders"]), 3)

    def test_a_name_is_needed(self):
        self.assertEqual(App().handle("POST", "/api/orders", {})[0], 400)
