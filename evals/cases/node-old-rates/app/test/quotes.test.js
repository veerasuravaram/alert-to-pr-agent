import assert from "node:assert/strict";
import { test } from "node:test";
import { createApp } from "../src/app.js";

test("an amount is turned into another currency", () => {
  assert.deepEqual(createApp().handle("GET", "/api/quotes/USD/1000"), [200, { currency: "USD", amount: 1100 }]);
});

test("an unknown currency is refused", () => {
  assert.equal(createApp().handle("GET", "/api/quotes/XXX/1000")[0], 404);
});
