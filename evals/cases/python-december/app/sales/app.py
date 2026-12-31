"""Finds the handler for a request."""

import re
import sys
import traceback
from datetime import date

from .reports import month_total


class App:
    def __init__(self):
        self.orders = []
        self.routes = [
            ("POST", "/api/orders", self.save),
            ("GET", "/api/reports/{year}/{month}", lambda body, year, month: month_total(self.orders, year, month)),
        ]

    def save(self, body):
        if not body.get("day") or not isinstance(body.get("amount"), int):
            return 400, {"error": "Day and amount are needed"}
        self.orders.append({"day": date.fromisoformat(body["day"]), "amount": body["amount"]})
        return 201, body

    def handle(self, method, path, body=None):
        """Return the status and the answer."""
        for wanted, route, work in self.routes:
            found = re.fullmatch(re.sub(r"{(\w+)}", r"(?P<\1>[\\w-]+)", route), path)
            if found and wanted == method:
                try:
                    return work(body or {}, **found.groupdict())
                except Exception as error:
                    log_error(method, route, error)
                    return 500, {"error": "Something went wrong"}
        return 404, {"error": "Not found"}


def log_error(method, route, error):
    print(f"500 on {method} {route}", file=sys.stderr)
    traceback.print_exception(error, file=sys.stderr)
