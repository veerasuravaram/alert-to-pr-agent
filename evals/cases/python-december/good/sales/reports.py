"""Sales reports."""

from datetime import date


def month_range(year, month):
    """The first day of the month, and the first day after it."""
    after = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return date(year, month, 1), after


def month_total(orders, year, month):
    start, end = month_range(int(year), int(month))
    found = [order for order in orders if start <= order["day"] < end]
    return 200, {"orders": len(found), "total": sum(order["amount"] for order in found)}
