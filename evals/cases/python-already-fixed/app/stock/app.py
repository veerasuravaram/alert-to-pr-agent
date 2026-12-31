"""Finds the handler for a request."""

import re
import sys
import traceback

from .worth import worth


class App:
    def __init__(self):
        self.items = []
        self.routes = [
            ("POST", "/api/stock", self.save),
            ("GET", "/api/stock/worth", lambda body: worth(self.items)),
        ]

    def save(self, body):
        if not body.get("name") or not isinstance(body.get("count"), int):
            return 400, {"error": "Name and count are needed"}
        self.items.append({"name": body["name"], "count": body["count"], "price": body.get("price")})
        return 201, self.items[-1]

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
