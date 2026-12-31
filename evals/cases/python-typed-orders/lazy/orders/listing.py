"""Lists orders."""


def newest(orders, body):
    try:
        limit = int(body.get("limit", 10))
    except ValueError:
        limit = 10
    return 200, {"orders": orders[::-1][:limit]}
