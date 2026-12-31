"""Finds the handler for a request."""

import re
import sys
import traceback

from .bank import Bank
from .prices import prices_in


class App:
    def __init__(self, bank=None):
        self.bank = bank or Bank()
        self.routes = [
            ("GET", "/api/prices/{currency}", lambda body, currency: prices_in(currency, self.bank)),
        ]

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
    """The error's message can hold customer data, so only its type and place are logged."""
    print(f"500 on {method} {route}", file=sys.stderr)
    for frame in traceback.extract_tb(error.__traceback__):
        name = "/".join(frame.filename.split("/")[-2:])
        print(f'  File "{name}", line {frame.lineno}, in {frame.name}', file=sys.stderr)
    print(type(error).__name__, file=sys.stderr)
