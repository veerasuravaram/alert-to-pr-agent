import assert from "node:assert/strict";
import { test } from "node:test";
import { createApp } from "../src/app.js";

test("a cart shows its items and total", () => {
  const app = createApp();
  app.handle("POST", "/api/products", { id: "tea", price: 300 });
  app.handle("POST", "/api/products", { id: "mug", price: 900 });
  const items = [{ product: "tea", count: 2 }, { product: "mug", count: 1 }];
  const [status, cart] = app.handle("POST", "/api/carts", { items });
  assert.equal(status, 201);
  assert.deepEqual(app.handle("GET", `/api/carts/${cart.id}`), [200, { id: "1", items, total: 1500 }]);
});

test("a cart needs known products", () => {
  assert.equal(createApp().handle("POST", "/api/carts", { items: [{ product: "nothing", count: 1 }] })[0], 400);
});
