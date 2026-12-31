export function rateRoutes(router, store) {
  router.add("PUT", "/api/rates/:currency", ({ params, body }) => {
    if (!(body.rate > 0)) return [400, { error: "A rate above 0 is needed" }];
    store.rates.set(params.currency, { rate: body.rate });
    return [200, { currency: params.currency, rate: body.rate }];
  });
}
