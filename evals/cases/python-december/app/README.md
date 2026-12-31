# Sales

Saves orders and reports sales, in plain Python with no packages.

- `POST /api/orders` saves an order: `day` (such as 2026-03-31) and `amount`, in cents.
- `GET /api/reports/{year}/{month}` counts and adds up the orders of one month, from its first day to its last.

Run the tests with `python -m unittest discover -s tests -t .`
