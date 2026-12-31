# Orders

Saves and lists orders, in plain Python with no packages.

- `POST /api/orders` saves an order with a `name`.
- `GET /api/orders` lists the newest orders first. `limit` sets how many, and is 10 if it's left out.

Input that is missing or wrong gets status 400 and an `error`.

Run the tests with `python -m unittest discover -s tests -t .`
