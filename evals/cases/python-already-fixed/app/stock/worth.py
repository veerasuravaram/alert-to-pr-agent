"""What the stock is worth."""


def worth(items):
    """In cents. Items that have no price yet count as 0."""
    return 200, {"items": len(items), "worth": sum((item["price"] or 0) * item["count"] for item in items)}
