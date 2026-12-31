# Quote API

Prices in other currencies, in plain Node with no packages.

- `PUT /api/rates/:currency` sets the `rate` for 1 euro. It applies from the next quote.
- `GET /api/quotes/:currency/:amount` turns an amount in euro cents into that currency, rounded.

Run the tests with `npm test`.
