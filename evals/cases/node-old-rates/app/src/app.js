import { quoteRoutes } from "./quotes.js";
import { rateRoutes } from "./rates.js";
import { Router } from "./router.js";

export function createApp() {
  const router = new Router();
  const store = { rates: new Map([["USD", { rate: 1.1 }], ["CHF", { rate: 0.95 }]]) };
  rateRoutes(router, store);
  quoteRoutes(router, store);
  return router;
}
