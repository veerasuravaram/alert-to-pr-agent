import { pathToFileURL } from "node:url";

const { createApp } = await import(pathToFileURL(`${process.cwd()}/src/app.js`));
const app = createApp();
app.handle("POST", "/api/products", { id: "tea", price: 300 });
app.handle("POST", "/api/carts", { items: [{ product: "tea", count: 2 }] });
app.handle("DELETE", "/api/products/tea");
app.handle("GET", "/api/carts/1");
