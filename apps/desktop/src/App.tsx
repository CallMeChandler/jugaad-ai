import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";

import { NAV_ITEMS, Sidebar } from "./components/Sidebar";
import { Banner } from "./components/ui/misc";
import { HistoryPage } from "./features/history/HistoryPage";
import { HomePage } from "./features/home/HomePage";
import { KnowledgePage } from "./features/knowledge/KnowledgePage";
import { NewSessionPage } from "./features/new-session/NewSessionPage";
import { MockInterviewPage } from "./features/practice/MockInterviewPage";
import { PracticePage } from "./features/practice/PracticePage";
import { SessionPage } from "./features/session/SessionPage";
import { SettingsPage } from "./features/settings/SettingsPage";
import { api } from "./lib/api";
import { API_URL } from "./lib/env";
import { useNav } from "./store/nav";

export function App() {
  const { route, go } = useNav();
  const health = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    retry: false,
    refetchInterval: (q) => (q.state.status === "error" ? 5_000 : 30_000),
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey) return;
      const item = NAV_ITEMS.find((i) => i.key === e.key);
      if (item && route.name !== "session") {
        e.preventDefault();
        go(item.route);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, route.name]);

  return (
    <div className="flex h-screen overflow-hidden bg-bg text-fg">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-accent focus:px-3 focus:py-2 focus:text-accent-fg"
      >
        Skip to content
      </a>
      <Sidebar />
      <main id="main" className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {health.isError ? (
          <div className="p-4 pb-0">
            <Banner tone="danger" title="Backend offline">
              Cannot reach {API_URL}. Start the API (see README → “Run locally”). Typed questions
              and live sessions need the backend; this message clears automatically when it is
              reachable.
            </Banner>
          </div>
        ) : null}
        {route.name === "session" ? (
          <SessionPage key={route.sessionId} sessionId={route.sessionId} />
        ) : (
          <div className="flex-1 overflow-y-auto">
            <div className="mx-auto max-w-5xl p-8">
              {route.name === "home" && <HomePage />}
              {route.name === "new-session" && <NewSessionPage initialMode={route.mode} />}
              {route.name === "practice" && <PracticePage />}
              {route.name === "mock" && (
                <MockInterviewPage key={route.sessionId} sessionId={route.sessionId} />
              )}
              {route.name === "knowledge" && <KnowledgePage />}
              {route.name === "history" && <HistoryPage />}
              {route.name === "settings" && <SettingsPage />}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
