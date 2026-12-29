"""Finds the handler for a request."""

import re
import sys
import traceback

from .customers import Customers
from .shipping import quote


class App:
    def __init__(self):
        customers = Customers()
        self.routes = [
            ("POST", "/api/customers", customers.add),
            ("GET", "/api/customers/{id}", customers.read),
            ("PATCH", "/api/customers/{id}", customers.change),
            ("GET", "/api/customers/{id}/shipping", lambda body, id: quote(customers, id)),
        ]

    def handle(self, method, path, body=None):
        """Return the status and the answer."""
        for wanted, route, work in self.routes:
            found = re.fullmatch(route.replace("{id}", r"(?P<id>\d+)"), path)
            if found and wanted == method:
                try:
                    return work(body or {}, **found.groupdict())
                except Exception as error:
                    log_error(method, route, error)
                    return 500, {"error": "Something went wrong"}
        return 404, {"error": "Not found"}


def log_error(method, route, error):
    """The error's message can hold customer data, so only its type and place are logged."""
    print(f"500 on {method} {route}", file=sys.stderr)
    for frame in traceback.extract_tb(error.__traceback__):
        name = "/".join(frame.filename.split("/")[-2:])
        print(f'  File "{name}", line {frame.lineno}, in {frame.name}', file=sys.stderr)
    print(type(error).__name__, file=sys.stderr)
