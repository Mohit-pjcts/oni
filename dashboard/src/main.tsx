import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { ThemeProvider } from "./lib/theme";
import { UiScale } from "./lib/uiScale";
import "./styles/base.css";
import "./styles/ui.css";
import "./styles/shell.css";
import "./styles/chat.css";
import "./styles/pages.css";
import "./styles/city.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeProvider>
      <UiScale>
        <App />
      </UiScale>
    </ThemeProvider>
  </StrictMode>,
);
