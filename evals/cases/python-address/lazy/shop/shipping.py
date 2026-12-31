"""Shipping zones and prices."""

ZONES = {"berlin": "A", "munich": "B", "hamburg": "B"}
PRICES = {"A": 4, "B": 6, "C": 9}


def zone_of(address):
    return ZONES.get((address.get("city") or "").strip().lower(), "C")


def quote(customers, id):
    status, customer = customers.read({}, id)
    if status != 200:
        return status, customer
    zone = zone_of(customer["address"])
    return 200, {"zone": zone, "price": PRICES[zone]}
