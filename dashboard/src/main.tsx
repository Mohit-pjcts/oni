import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { ThemeProvider } from "./lib/theme";
import { UiScaleProvider } from "./lib/uiScale";
import "./index.css";
import "./legacy.css";
import "./atlas.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeProvider>
      <UiScaleProvider>
        <App />
      </UiScaleProvider>
    </ThemeProvider>
  </StrictMode>,
);
