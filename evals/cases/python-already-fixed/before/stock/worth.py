"""What the stock is worth."""


def worth(items):
    """In cents."""
    return 200, {"items": len(items), "worth": sum(item["price"] * item["count"] for item in items)}
