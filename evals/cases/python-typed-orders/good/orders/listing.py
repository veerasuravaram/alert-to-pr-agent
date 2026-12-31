"""Lists orders."""


def newest(orders, body):
    try:
        limit = int(body.get("limit", 10))
    except ValueError:
        return 400, {"error": "The limit must be a number"}
    return 200, {"orders": orders[::-1][:limit]}
