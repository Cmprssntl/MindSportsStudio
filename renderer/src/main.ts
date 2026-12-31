import "./style.css";
import { App } from "./app";

const appRoot = document.querySelector<HTMLDivElement>("#app");
if (!appRoot) {
  throw new Error("#app not found");
}

const app = new App(appRoot);
void app.mount();
