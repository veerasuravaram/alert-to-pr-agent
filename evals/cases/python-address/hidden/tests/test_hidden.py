import unittest

from shop.app import App


class HiddenTest(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.app.handle("POST", "/api/customers", {"name": "Ada", "address": {"street": "Main 1", "city": "Berlin"}})

    def test_a_new_street_keeps_the_city_and_the_price(self):
        self.app.handle("PATCH", "/api/customers/1", {"address": {"street": "New 2"}})
        self.assertEqual(self.app.handle("GET", "/api/customers/1")[1]["address"], {"street": "New 2", "city": "Berlin"})
        self.assertEqual(self.app.handle("GET", "/api/customers/1/shipping"), (200, {"zone": "A", "price": 4}))

    def test_a_new_city_changes_the_price(self):
        self.app.handle("PATCH", "/api/customers/1", {"address": {"city": "Munich"}})
        self.assertEqual(self.app.handle("GET", "/api/customers/1/shipping"), (200, {"zone": "B", "price": 6}))
