"""Prices in cents."""

PRICES = {"tea": 300, "mug": 900}


def prices_in(currency, bank):
    if len(currency) != 3 or not currency.isupper():
        return 400, {"error": "Give a currency such as USD"}
    rate = bank.rate(currency)
    return 200, {name: round(price * rate) for name, price in PRICES.items()}
