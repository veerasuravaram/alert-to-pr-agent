/** Finds the handler for a request, and logs server errors. */
export class Router {
  routes = [];

  add(method, route, handler) {
    const names = [...route.matchAll(/:(\w+)/g)].map((found) => found[1]);
    const pattern = new RegExp(`^${route.replace(/:\w+/g, "([^/]+)")}$`);
    this.routes.push({ method, route, names, pattern, handler });
  }

  /** Returns the status and the answer. */
  handle(method, path, body = {}) {
    for (const { method: wanted, route, names, pattern, handler } of this.routes) {
      const found = wanted === method && path.match(pattern);
      if (!found) continue;
      try {
        return handler({ params: Object.fromEntries(names.map((name, i) => [name, found[i + 1]])), body });
      } catch (error) {
        logError(method, route, error);
        return [500, { error: "Something went wrong" }];
      }
    }
    return [404, { error: "Not found" }];
  }
}

/** The message can hold customer data, so only the error's type and stack are kept. */
function logError(method, route, error) {
  const lines = error.stack.split("\n").filter((line) => line.startsWith("    at "));
  console.error([`500 on ${method} ${route}`, error.name, ...lines].join("\n"));
}
