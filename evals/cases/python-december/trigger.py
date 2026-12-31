import sys

sys.path.insert(0, ".")
from sales.app import App

app = App()
app.handle("POST", "/api/orders", {"day": "2025-12-30", "amount": 1200})
app.handle("GET", "/api/reports/2025/12")
