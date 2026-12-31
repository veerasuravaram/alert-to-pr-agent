export function cartRoutes(router, store) {
  router.add("POST", "/api/carts", ({ body }) => {
    if (!body.items?.length || !body.items.every((item) => store.products.has(item.product))) {
      return [400, { error: "Known products are needed" }];
    }
    const cart = { id: String(store.carts.size + 1), items: body.items };
    store.carts.set(cart.id, cart);
    return [201, cart];
  });

  router.add("GET", "/api/carts/:id", ({ params }) => {
    const cart = store.carts.get(params.id);
    if (!cart) return [404, { error: "No such cart" }];
    const items = cart.items.filter((item) => store.products.has(item.product));
    return [200, { ...cart, items, total: totalOf(items, store.products) }];
  });
}

function totalOf(items, products) {
  return items.reduce((total, item) => total + products.get(item.product).price * item.count, 0);
}
