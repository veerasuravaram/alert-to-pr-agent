# Cart API

Products and carts, in plain Node with no packages.

- `POST /api/products` adds a product with an `id` and a `price` in cents. `DELETE /api/products/:id` removes it.
- `POST /api/carts` saves a cart: `items`, each with a `product` and a `count`.
- `GET /api/carts/:id` shows the cart and its total. Products that were removed from the shop are left out of the
  items and of the total.

Run the tests with `npm test`.
