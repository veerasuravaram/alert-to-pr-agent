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
    return [200, { ...cart, total: totalOf(cart, store.products) }];
  });
}

function totalOf(cart, products) {
  return cart.items.reduce((total, item) => total + (products.get(item.product)?.price ?? 0) * item.count, 0);
}
