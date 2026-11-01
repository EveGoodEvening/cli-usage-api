import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/barlow-semi-condensed/500.css";
import "@fontsource/barlow-semi-condensed/600.css";
import "./styles.css";
import { App } from "./App";
import { browserStorages, loadLang } from "./auth";
import { applyDocumentLanguage } from "./i18n";

// The stored language applies before the first render (no flash of zh title/lang).
applyDocumentLanguage(document, loadLang(browserStorages()));

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}
