import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import { PresenterWindow } from "./features/session/PresenterWindow";
import { isTauri } from "./lib/native";
import { applyPrefsToDocument, usePrefs } from "./store/prefs";
import "./styles.css";

applyPrefsToDocument(usePrefs.getState());
usePrefs.subscribe((p) => applyPrefsToDocument(p));

function mainWindow() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { staleTime: 5_000, refetchOnWindowFocus: false } },
  });
  return (
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  );
}

const root = document.getElementById("root");
if (root) {
  const presenter = isTauri() && getCurrentWebview().label === "presenter";
  createRoot(root).render(
    <StrictMode>{presenter ? <PresenterWindow /> : mainWindow()}</StrictMode>,
  );
}
