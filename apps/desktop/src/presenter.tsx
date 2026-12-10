/**
 * Entry point of the read-only presenter window (presenter.html). It is a separate
 * Vite entry, so this window never loads the main app: no API client, realtime
 * session or capture code is in its bundle.
 */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { PresenterWindow } from "./features/session/PresenterWindow";
import { applyPrefsToDocument, usePrefs } from "./store/prefs";
import "./styles.css";

applyPrefsToDocument(usePrefs.getState());
usePrefs.subscribe((p) => applyPrefsToDocument(p));

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <PresenterWindow />
    </StrictMode>,
  );
}
