import sys

sys.path.insert(0, ".")
from stock.app import App

app = App()
app.handle("POST", "/api/stock", {"name": "Mug", "count": 1})
app.handle("GET", "/api/stock/worth")
