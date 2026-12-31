"""Finds the handler for a request."""

import re
import sys
import traceback

from .listing import newest


class App:
    def __init__(self):
        self.orders = []
        self.routes = [
            ("POST", "/api/orders", self.save),
            ("GET", "/api/orders", lambda body: newest(self.orders, body)),
        ]

    def save(self, body):
        if not body.get("name"):
            return 400, {"error": "A name is needed"}
        self.orders.append({"id": len(self.orders) + 1, "name": body["name"]})
        return 201, self.orders[-1]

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
