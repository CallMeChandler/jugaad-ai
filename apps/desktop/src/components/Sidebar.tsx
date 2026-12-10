import { Wordmark } from "@jugaad/ui/logo";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  BookOpen,
  GraduationCap,
  History,
  House,
  Minimize2,
  Plus,
  Settings,
  UserRound,
  WifiOff,
} from "lucide-react";

import { api } from "../lib/api";
import { describeNativeError, isTauri, native } from "../lib/native";
import { useNav, type Route } from "../store/nav";
import { useSession } from "../store/session";
import { Button } from "./ui/button";
import { Badge } from "./ui/misc";

export const NAV_ITEMS: { label: string; route: Route; icon: typeof House; key: string }[] = [
  { label: "Home", route: { name: "home" }, icon: House, key: "1" },
  { label: "New session", route: { name: "new-session" }, icon: Plus, key: "2" },
  { label: "Practice", route: { name: "practice" }, icon: GraduationCap, key: "3" },
  { label: "Knowledge", route: { name: "knowledge" }, icon: BookOpen, key: "4" },
  { label: "History", route: { name: "history" }, icon: History, key: "5" },
  { label: "Settings", route: { name: "settings" }, icon: Settings, key: "6" },
];

export function Sidebar() {
  const { route, go } = useNav();
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });
  const liveRemaining = useSession((s) =>
    route.name === "session" && s.view?.sessionId === route.sessionId
      ? s.view.usage?.remainingSeconds
      : undefined,
  );
  const hide = useMutation({ mutationFn: native.hideMainToTray });
  const quota = me.data?.quota;
  const remaining = Math.max(0, liveRemaining ?? quota?.remaining_seconds ?? 0);
  const showSeconds = remaining > 0 && remaining < 60;
  const trayError = hide.isError
    ? describeNativeError(hide.error)
    : hide.data && hide.data.status !== "hidden"
      ? hide.data.reason
      : null;

  return (
    <nav aria-label="Main" className="workspace-nav">
      <div className="nav-brand">
        <Wordmark />
        {isTauri() ? (
          <Button
            size="icon"
            variant="ghost"
            className="ml-auto shrink-0 text-muted"
            title="Minimize to tray"
            aria-label="Minimize to tray"
            disabled={hide.isPending}
            onClick={() => hide.mutate()}
          >
            <Minimize2 className="size-4" aria-hidden />
          </Button>
        ) : null}
        {trayError ? (
          <p role="alert" className="basis-full text-xs text-danger">
            {trayError}
          </p>
        ) : null}
      </div>
      <ul className="nav-links">
        {NAV_ITEMS.map(({ label, route: r, icon: Icon, key }) => {
          const active = route.name === r.name || (route.name === "mock" && r.name === "practice");
          return (
            <li key={label}>
              <button
                type="button"
                onClick={() => go(r)}
                aria-current={active ? "page" : undefined}
                className="nav-link"
              >
                <Icon className="size-[1.1rem] shrink-0" aria-hidden />
                <span>{label}</span>
                {route.name !== "session" ? (
                  <kbd aria-hidden>
                    {/Mac/.test(navigator.platform) ? "⌘" : "Ctrl"} {key}
                  </kbd>
                ) : null}
              </button>
            </li>
          );
        })}
      </ul>
      <div className="nav-account">
        {me.data ? (
          <>
            {quota ? (
              <div
                className="nav-quota"
                title={`${remaining} seconds remaining · ${quota.plan} plan`}
              >
                <div className="flex items-baseline gap-2">
                  <span className="fare-meter font-mono text-xl tabular-nums">
                    {showSeconds ? remaining : Math.floor(remaining / 60)}
                  </span>
                  <span className="text-xs font-medium text-muted">
                    {showSeconds ? "sec left" : "min left"}
                  </span>
                </div>
                <div className="quota-track" aria-hidden>
                  <div
                    style={{
                      width: `${Math.min(100, (remaining / Math.max(1, quota.practice_seconds_limit)) * 100)}%`,
                    }}
                  />
                </div>
                <p className="quota-plan text-xs text-muted">
                  <span className="capitalize">{quota.plan}</span> plan
                </p>
              </div>
            ) : null}
            <div className="nav-profile">
              <UserRound className="size-4 shrink-0 text-muted" aria-hidden />
              <span className="min-w-0 truncate text-xs font-semibold" title={me.data.display_name}>
                {me.data.display_name}
              </span>
              {me.data.provider_mode === "mock" ? (
                <Badge tone="warn">MOCK</Badge>
              ) : (
                <Badge tone="accent">LIVE AI</Badge>
              )}
            </div>
          </>
        ) : me.isError ? (
          <span className="inline-flex items-center gap-1.5 text-xs text-danger">
            <WifiOff className="size-4" aria-hidden /> Backend offline
          </span>
        ) : (
          <span className="text-xs text-muted">Connecting…</span>
        )}
      </div>
    </nav>
  );
}
