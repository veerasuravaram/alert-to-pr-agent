export function productRoutes(router, store) {
  router.add("POST", "/api/products", ({ body }) => {
    if (!body.id || !Number.isInteger(body.price)) return [400, { error: "An id and a price are needed" }];
    store.products.set(body.id, { id: body.id, price: body.price });
    return [201, store.products.get(body.id)];
  });

  router.add("DELETE", "/api/products/:id", ({ params }) =>
    store.products.delete(params.id) ? [204, null] : [404, { error: "No such product" }]);
}
