import unittest

from shop.app import App


class CustomersTest(unittest.TestCase):
    def test_a_customer_can_be_added_changed_and_read(self):
        app = App()
        status, customer = app.handle("POST", "/api/customers", {"name": "Ada", "address": {"street": "Main 1", "city": "Berlin"}})
        self.assertEqual(status, 201)
        app.handle("PATCH", f"/api/customers/{customer['id']}", {"name": "Ada L"})
        self.assertEqual(app.handle("GET", f"/api/customers/{customer['id']}")[1]["name"], "Ada L")
        self.assertEqual(app.handle("GET", f"/api/customers/{customer['id']}/shipping"), (200, {"zone": "A", "price": 4}))

    def test_a_city_is_needed(self):
        self.assertEqual(App().handle("POST", "/api/customers", {"name": "Ada"})[0], 400)
