import { pathToFileURL } from "node:url";

const { createApp } = await import(pathToFileURL(`${process.cwd()}/src/app.js`));
const app = createApp();
app.handle("GET", "/api/quotes/USD/1000");
app.handle("PUT", "/api/rates/GBP", { rate: 0.85 });
app.handle("GET", "/api/quotes/GBP/1000");
