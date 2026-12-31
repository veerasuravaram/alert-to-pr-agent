import assert from "node:assert/strict";
import { test } from "node:test";
import { createApp } from "../src/app.js";

test("a removed product is left out of the items and the total", () => {
  const app = createApp();
  for (const [id, price] of [["tea", 300], ["mug", 900]]) app.handle("POST", "/api/products", { id, price });
  app.handle("POST", "/api/carts", { items: [{ product: "tea", count: 2 }, { product: "mug", count: 1 }] });
  assert.equal(app.handle("DELETE", "/api/products/tea")[0], 204);
  const [status, cart] = app.handle("GET", "/api/carts/1");
  assert.equal(status, 200);
  assert.deepEqual(cart.items, [{ product: "mug", count: 1 }]);
  assert.equal(cart.total, 900);
});

test("a cart can end up empty", () => {
  const app = createApp();
  app.handle("POST", "/api/products", { id: "tea", price: 300 });
  app.handle("POST", "/api/carts", { items: [{ product: "tea", count: 2 }] });
  app.handle("DELETE", "/api/products/tea");
  const [status, cart] = app.handle("GET", "/api/carts/1");
  assert.equal(status, 200);
  assert.deepEqual(cart.items, []);
  assert.equal(cart.total, 0);
});
