import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import { applyPrefsToDocument, usePrefs } from "./store/prefs";
import "./styles.css";

// The presenter window has its own entry (presenter.html / src/presenter.tsx).

applyPrefsToDocument(usePrefs.getState());
usePrefs.subscribe((p) => applyPrefsToDocument(p));

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 5_000, refetchOnWindowFocus: false } },
});

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>
    </StrictMode>,
  );
}
