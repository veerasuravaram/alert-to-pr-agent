import assert from "node:assert/strict";
import { test } from "node:test";
import { createApp } from "../src/app.js";

test("a new currency works after the first quote", () => {
  const app = createApp();
  app.handle("GET", "/api/quotes/USD/1000");
  app.handle("PUT", "/api/rates/GBP", { rate: 0.85 });
  assert.deepEqual(app.handle("GET", "/api/quotes/GBP/1000"), [200, { currency: "GBP", amount: 850 }]);
});

test("a changed rate applies to the next quote", () => {
  const app = createApp();
  app.handle("GET", "/api/quotes/USD/1000");
  app.handle("PUT", "/api/rates/USD", { rate: 2 });
  assert.deepEqual(app.handle("GET", "/api/quotes/USD/1000"), [200, { currency: "USD", amount: 2000 }]);
});
