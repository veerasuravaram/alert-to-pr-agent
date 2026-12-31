"""Lists orders."""


def newest(orders, body):
    limit = int(body.get("limit", 10))
    return 200, {"orders": orders[::-1][:limit]}
