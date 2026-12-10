/**
 * Entry point of the read-only presenter window (presenter.html). It is a separate
 * Vite entry, so this window never loads the main app: no API client, realtime
 * session or capture code is in its bundle.
 */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { PresenterWindow } from "./features/session/PresenterWindow";
import { bindAppearancePreferences } from "./store/prefs";
import "./styles.css";
import "./features/session/presenter.css";

bindAppearancePreferences();

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <PresenterWindow />
    </StrictMode>,
  );
}
