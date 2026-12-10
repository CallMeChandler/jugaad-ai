import { useQuery } from "@tanstack/react-query";
import { useId } from "react";

import { Field, Select, Switch } from "../../components/ui/form";
import { Badge, Card, Kbd, PageHeader } from "../../components/ui/misc";
import { api } from "../../lib/api";
import { API_URL } from "../../lib/env";
import { isTauri } from "../../lib/native";
import { FONT_SCALES, usePrefs, type Theme } from "../../store/prefs";
import { AccountDataCard, GitHubCard, PlanUsageCard, ProvidersCard } from "./AccountCards";
import { AudioDevicesCard, SystemAudioCard } from "./AudioDevicesCard";
import { PlatformSupportCard } from "./PlatformSupportCard";

const SHORTCUTS: [string, string][] = [
  ["Ctrl 1–6", "Navigate sections (outside a session)"],
  ["Enter", "Ask the typed question"],
  ["Shift Enter", "New line in the question box"],
  ["/", "Focus the question box"],
  ["Esc", "Stop the answer being generated"],
  ["Ctrl Shift P", "Pause / resume the session"],
  ["Ctrl Shift E", "End the session (asks to confirm)"],
];

export function SettingsPage() {
  const id = useId();
  const prefs = usePrefs();
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, retry: false });

  return (
    <div>
      <PageHeader title="Settings" />
      <div className="grid gap-6 md:grid-cols-2">
        <Card className="space-y-4 p-5">
          <h2 className="font-semibold">Appearance and accessibility</h2>
          <Field label="Theme" htmlFor={`${id}-theme`}>
            <Select
              id={`${id}-theme`}
              value={prefs.theme}
              onChange={(e) => prefs.setTheme(e.target.value as Theme)}
            >
              <option value="auto">Auto · black and yellow</option>
              <option value="dark">Dark</option>
              <option value="light">Light</option>
            </Select>
          </Field>
          <Field label="Text size" htmlFor={`${id}-scale`} hint="Scales all text up to 200%.">
            <Select
              id={`${id}-scale`}
              value={prefs.fontScale}
              onChange={(e) => prefs.setFontScale(Number(e.target.value))}
            >
              {FONT_SCALES.map((s) => (
                <option key={s} value={s}>
                  {Math.round(s * 100)}%
                </option>
              ))}
            </Select>
          </Field>
          <Switch
            label="Reduce motion"
            checked={prefs.reducedMotion}
            onCheckedChange={prefs.setReducedMotion}
            description="Disables decorative animation. The OS reduced-motion setting is always respected."
          />
        </Card>

        <PlatformSupportCard />
        <AudioDevicesCard />
        <SystemAudioCard />
        <ProvidersCard me={me.data} />
        <GitHubCard me={me.data} />
        <PlanUsageCard me={me.data} />
        <AccountDataCard />

        <Card className="p-5">
          <h2 className="mb-3 font-semibold">Keyboard shortcuts</h2>
          <dl className="space-y-2 text-sm">
            {SHORTCUTS.map(([k, d]) => (
              <div key={k} className="flex items-center justify-between gap-4">
                <dt>
                  <Kbd>{k}</Kbd>
                </dt>
                <dd className="text-right text-muted">{d}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-3 text-xs text-muted">
            Shortcuts work inside Jugaad only. Jugaad never sends keystrokes to other apps.
          </p>
        </Card>

        <Card className="space-y-2 p-5 text-sm">
          <h2 className="mb-1 font-semibold">Service</h2>
          <p>
            Backend: <span className="font-mono text-xs">{API_URL}</span>{" "}
            {health.isSuccess ? (
              <Badge tone="accent">online</Badge>
            ) : (
              <Badge tone="danger">offline</Badge>
            )}
          </p>
          <p>
            AI providers:{" "}
            {me.data?.provider_mode === "real" ? (
              <Badge tone="accent">real (configured on server)</Badge>
            ) : (
              <Badge tone="warn">mock — deterministic fixtures, no model calls</Badge>
            )}
          </p>
          <p>Account: {me.data ? `${me.data.display_name} (${me.data.auth})` : "—"}</p>
          <p>App: {isTauri() ? "desktop" : "browser preview (no native capture)"}</p>
          <h3 className="pt-3 font-medium">Privacy defaults</h3>
          <ul className="list-disc space-y-1 pl-5 text-muted">
            <li>Raw audio is streamed for transcription and never written to disk.</li>
            <li>Transcripts and answers are kept only for sessions where you turn saving on.</li>
            <li>Screenshots are never captured automatically.</li>
            <li>Logs exclude transcripts, documents, prompts and keys.</li>
          </ul>
        </Card>
      </div>
    </div>
  );
}
