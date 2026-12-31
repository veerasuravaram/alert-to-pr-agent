function rateOf(store, currency) {
  return store.rates.get(currency).rate;
}

export function quoteRoutes(router, store) {
  router.add("GET", "/api/quotes/:currency/:amount", ({ params }) => {
    if (!store.rates.has(params.currency)) return [404, { error: "Unknown currency" }];
    return [200, { currency: params.currency, amount: Math.round(Number(params.amount) * rateOf(store, params.currency)) }];
  });
}
