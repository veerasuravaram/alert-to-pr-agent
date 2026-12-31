# Stock

Counts what is in stock, in plain Python with no packages.

- `POST /api/stock` adds an item: `name`, `count` and, if it is known, `price` in cents.
- `GET /api/stock/worth` gives what the stock is worth. Items that have no price yet count as 0.

Run the tests with `python -m unittest discover -s tests -t .`
