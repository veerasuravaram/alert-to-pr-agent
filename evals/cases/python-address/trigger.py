import sys

sys.path.insert(0, ".")
from shop.app import App

app = App()
app.handle("POST", "/api/customers", {"name": "Ada", "address": {"street": "Main 1", "city": "Berlin"}})
app.handle("PATCH", "/api/customers/1", {"address": {"street": "New 2"}})
app.handle("GET", "/api/customers/1/shipping")
