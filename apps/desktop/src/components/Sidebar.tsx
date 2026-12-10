import { useMutation, useQuery } from "@tanstack/react-query";
import { BookOpen, GraduationCap, History, Home, Minimize2, Plus, Settings } from "lucide-react";

import { api } from "../lib/api";
import { describeNativeError, isTauri, native } from "../lib/native";
import { cn } from "../lib/utils";
import { useNav, type Route } from "../store/nav";
import { Wordmark } from "@jugaad/ui/logo";
import { Button } from "./ui/button";
import { Badge } from "./ui/misc";

const items: { label: string; route: Route; icon: typeof Home; key: string }[] = [
  { label: "Home", route: { name: "home" }, icon: Home, key: "1" },
  { label: "New session", route: { name: "new-session" }, icon: Plus, key: "2" },
  { label: "Practice", route: { name: "practice" }, icon: GraduationCap, key: "3" },
  { label: "Knowledge", route: { name: "knowledge" }, icon: BookOpen, key: "4" },
  { label: "History", route: { name: "history" }, icon: History, key: "5" },
  { label: "Settings", route: { name: "settings" }, icon: Settings, key: "6" },
];

export const NAV_ITEMS = items;

export function Sidebar() {
  const { route, go } = useNav();
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });
  const hide = useMutation({ mutationFn: native.hideMainToTray });
  const quota = me.data?.quota;
  const trayError = hide.isError
    ? describeNativeError(hide.error)
    : hide.data && hide.data.status !== "hidden"
      ? hide.data.reason
      : null;
  return (
    <nav aria-label="Main" className="flex w-60 shrink-0 flex-col border-r border-line bg-surface">
      <div className="px-5 py-5">
        <Wordmark />
        {isTauri() ? (
          <>
            <Button
              size="sm"
              variant="ghost"
              className="mt-3 w-full justify-start"
              disabled={hide.isPending}
              onClick={() => hide.mutate()}
            >
              <Minimize2 className="h-4 w-4" aria-hidden /> Minimize to tray
            </Button>
            {trayError ? (
              <p role="alert" className="mt-2 text-xs text-danger">
                {trayError}
              </p>
            ) : null}
          </>
        ) : null}
      </div>
      <ul className="flex flex-1 flex-col gap-1 px-3">
        {items.map(({ label, route: r, icon: Icon, key }) => {
          const active = route.name === r.name || (route.name === "mock" && r.name === "practice");
          return (
            <li key={label}>
              <button
                type="button"
                onClick={() => go(r)}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex w-full items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors",
                  active
                    ? "bg-raised font-medium text-fg"
                    : "text-muted hover:bg-raised hover:text-fg",
                )}
              >
                <Icon className="h-4 w-4" aria-hidden />
                <span className="flex-1 text-left">{label}</span>
                <span className="font-mono text-[0.7rem] text-muted" aria-hidden>
                  Ctrl {key}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
      <div className="border-t border-line p-4 text-xs">
        {me.data ? (
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="truncate font-medium" title={me.data.display_name}>
                {me.data.display_name}
              </span>
              {me.data.provider_mode === "mock" ? (
                <Badge tone="warn">MOCK</Badge>
              ) : (
                <Badge tone="accent">LIVE AI</Badge>
              )}
            </div>
            {quota ? (
              <div>
                <div className="flex justify-between text-muted">
                  <span>Plan: {quota.plan}</span>
                  <span>{Math.round(quota.remaining_seconds / 60)} min left</span>
                </div>
                <div className="mt-1 h-1.5 overflow-hidden rounded bg-raised" aria-hidden>
                  <div
                    className="h-full bg-accent"
                    style={{
                      width: `${Math.min(100, (quota.practice_seconds_used / Math.max(1, quota.practice_seconds_limit)) * 100)}%`,
                    }}
                  />
                </div>
              </div>
            ) : null}
          </div>
        ) : me.isError ? (
          <span className="text-danger">Backend offline</span>
        ) : (
          <span className="text-muted">Connecting…</span>
        )}
      </div>
    </nav>
  );
}
