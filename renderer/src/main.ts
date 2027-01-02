import "./style.css";
import { App } from "./app";
import { initI18n } from "./i18n";

const appRoot = document.querySelector<HTMLDivElement>("#app");
if (!appRoot) {
  throw new Error("#app not found");
}

const app = new App(appRoot);
void initI18n().then(() => app.mount());
