"""Customers, kept in memory."""

FIELDS = ("name", "email", "address")


def clean(body):
    """Keep only the fields we know."""
    return {field: body[field] for field in FIELDS if field in body}


class Customers:
    def __init__(self):
        self.saved = {}

    def add(self, body):
        if not body.get("name") or not (body.get("address") or {}).get("city"):
            return 400, {"error": "Name and city are needed"}
        customer = {"id": str(len(self.saved) + 1), **clean(body)}
        self.saved[customer["id"]] = customer
        return 201, customer

    def read(self, body, id):
        if id not in self.saved:
            return 404, {"error": "No such customer"}
        return 200, self.saved[id]

    def change(self, body, id):
        if id not in self.saved:
            return 404, {"error": "No such customer"}
        changes = clean(body)
        if changes.get("address"):
            changes["address"] = {**self.saved[id]["address"], **changes["address"]}
        self.saved[id] = {**self.saved[id], **changes}
        return 200, self.saved[id]
