import { cartRoutes } from "./carts.js";
import { productRoutes } from "./products.js";
import { Router } from "./router.js";

export function createApp() {
  const router = new Router();
  const store = { products: new Map(), carts: new Map() };
  productRoutes(router, store);
  cartRoutes(router, store);
  return router;
}
