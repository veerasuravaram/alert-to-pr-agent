"""Asks the bank for its rates."""

import json
import os
from urllib.request import urlopen


class Bank:
    def __init__(self):
        self.address = os.environ.get("BANK_URL", "http://bank.internal/rates")
        self.seconds = float(os.environ.get("BANK_TIMEOUT", "5"))

    def rate(self, currency):
        with urlopen(f"{self.address}/{currency}", timeout=self.seconds) as answer:
            return json.load(answer)["rate"]
