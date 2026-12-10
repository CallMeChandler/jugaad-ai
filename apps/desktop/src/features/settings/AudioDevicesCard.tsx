import { TriangleAlert } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { usePlatform } from "../../lib/platform";

import { Button } from "../../components/ui/button";
import { Field, Select } from "../../components/ui/form";
import { Banner, Card } from "../../components/ui/misc";
import {
  describeNativeError,
  isTauri,
  native,
  type AudioDevice,
  type CaptureStatus,
} from "../../lib/native";
import { usePrefs } from "../../store/prefs";

/** Device picker + live input meter. The test stream stays on this device and is never sent anywhere. */
export function AudioDevicesCard() {
  const id = useId();
  const [devices, setDevices] = useState<AudioDevice[] | null>(null);
  const saved = usePrefs((p) => p.micDeviceId);
  const setMicDevice = usePrefs((p) => p.setMicDevice);
  const [device, setDevice] = useState<string>(saved ?? "");
  const [status, setStatus] = useState<CaptureStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const testing = status?.state === "testing";

  useEffect(() => {
    if (!isTauri()) return;
    native
      .listDevices()
      .then((d) => {
        setDevices(d);
        // Keep the saved choice if it still exists; otherwise fall back to the system default.
        setDevice((cur) =>
          cur && d.some((x) => x.id === cur) ? cur : (d.find((x) => x.is_default)?.id ?? ""),
        );
      })
      .catch((e: unknown) => setError(describeNativeError(e)));
    let unlisten: (() => void) | undefined;
    void native.onCaptureStatus(setStatus).then((u) => (unlisten = u));
    return () => {
      unlisten?.();
      void native.stopLevelTest().catch(() => undefined);
    };
  }, []);

  if (!isTauri()) {
    return (
      <Card className="p-5">
        <h2 className="mb-2 font-semibold">Audio devices</h2>
        <p className="text-sm text-muted">
          Microphone selection and testing are available in the Jugaad desktop app. The browser
          preview does not capture audio.
        </p>
      </Card>
    );
  }

  const level = status?.level_dbfs ?? -90;
  const pct = Math.max(0, Math.min(100, ((level + 60) / 60) * 100));

  return (
    <Card className="space-y-4 p-5">
      <h2 className="font-semibold">Audio devices</h2>
      {error ? <Banner title="Could not list devices">{error}</Banner> : null}
      <Field label="Microphone" htmlFor={`${id}-dev`}>
        <Select
          id={`${id}-dev`}
          value={device}
          onChange={(e) => {
            setDevice(e.target.value);
            setMicDevice(e.target.value || null);
          }}
          disabled={testing}
        >
          {(devices ?? [])
            .filter((d) => d.kind === "input")
            .map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
                {d.is_default ? " (default)" : ""}
              </option>
            ))}
        </Select>
      </Field>
      <div>
        <div className="mb-1 flex justify-between text-xs text-muted">
          <span>Input level</span>
          <span className="font-mono">{testing ? `${level.toFixed(0)} dBFS` : "—"}</span>
        </div>
        <div
          className="h-2 overflow-hidden rounded bg-raised"
          role="meter"
          aria-label="Microphone input level"
          aria-valuemin={-60}
          aria-valuemax={0}
          aria-valuenow={Math.round(level)}
        >
          <div
            className="h-full bg-accent transition-[width] duration-100"
            style={{ width: `${testing ? pct : 0}%` }}
          />
        </div>
      </div>
      {status?.state === "error" && status.error ? (
        <Banner title="Microphone error">{status.error}</Banner>
      ) : null}
      <Button
        variant={testing ? "danger" : "secondary"}
        onClick={() => {
          setError(null);
          const p = testing ? native.stopLevelTest() : native.startLevelTest(device || null);
          p.catch((e: unknown) => setError(describeNativeError(e)));
        }}
      >
        {testing ? "Stop test (releases the microphone)" : "Test microphone"}
      </Button>
    </Card>
  );
}

/**
 * Choose which output's sound to capture as "system audio" in authorized live
 * sessions (Linux: PulseAudio/PipeWire monitor sources; Windows/macOS: output-device
 * loopback, untested — see Settings → Platform support). Choosing does not
 * capture anything; capture only runs while a consented session is running.
 */
export function SystemAudioCard() {
  const platform = usePlatform();
  const cap = platform.data?.capabilities.system_audio;
  if (!isTauri()) return null;
  if (cap?.status === "unavailable") {
    return (
      <Card className="space-y-2 p-5">
        <h2 className="font-semibold">System audio</h2>
        <p className="text-sm text-muted">{cap.detail}</p>
      </Card>
    );
  }
  return <SystemAudioPicker untested={cap?.status === "untested" ? cap.detail : null} />;
}

function SystemAudioPicker({ untested }: { untested: string | null }) {
  const id = useId();
  const [sources, setSources] = useState<AudioDevice[] | null>(null);
  const saved = usePrefs((p) => p.systemDeviceId);
  const setSystemDevice = usePrefs((p) => p.setSystemDevice);
  const [status, setStatus] = useState<CaptureStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const testing = status?.state === "testing";

  useEffect(() => {
    if (!isTauri()) return;
    native
      .listSystemSources()
      .then(setSources)
      .catch((e: unknown) => setError(describeNativeError(e)));
    let unlisten: (() => void) | undefined;
    void native.onCaptureStatus(setStatus, "system").then((u) => (unlisten = u));
    return () => {
      unlisten?.();
      void native.stopLevelTest("system").catch(() => undefined);
    };
  }, []);

  const stillThere = saved && sources?.some((d) => d.id === saved);
  const level = status?.level_dbfs ?? -90;
  const pct = Math.max(0, Math.min(100, ((level + 60) / 60) * 100));

  return (
    <Card className="space-y-4 p-5">
      <div>
        <h2 className="font-semibold">System audio (authorized live only)</h2>
        <p className="mt-1 text-sm text-muted">
          Captures the sound playing on one output you choose — for example the other side of a call
          — only while an authorized live session with system-audio consent is running. The session
          header shows when it is on.
        </p>
      </div>
      {untested ? (
        <Banner tone="warn" title="Not yet tested on this operating system">
          {untested}
        </Banner>
      ) : null}
      {error ? <Banner title="System audio is not available">{error}</Banner> : null}
      {sources !== null ? (
        <Field label="Output to capture" htmlFor={`${id}-sys`}>
          <Select
            id={`${id}-sys`}
            value={stillThere ? saved : ""}
            onChange={(e) => setSystemDevice(e.target.value || null)}
            disabled={testing}
          >
            <option value="">Not chosen (system audio off)</option>
            {sources.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
                {d.is_default ? " (current output)" : ""}
              </option>
            ))}
          </Select>
        </Field>
      ) : null}
      {saved && sources !== null && !stillThere ? (
        <p className="text-xs text-warn">
          <TriangleAlert aria-hidden className="mr-1 inline size-[1em]" />
          The previously chosen output is no longer available.
        </p>
      ) : null}
      {stillThere ? (
        <>
          <div>
            <div className="mb-1 flex justify-between text-xs text-muted">
              <span>Output level (test only — nothing is sent)</span>
              <span className="font-mono">{testing ? `${level.toFixed(0)} dBFS` : "—"}</span>
            </div>
            <div
              className="h-2 overflow-hidden rounded bg-raised"
              role="meter"
              aria-label="System audio level"
              aria-valuemin={-60}
              aria-valuemax={0}
              aria-valuenow={Math.round(level)}
            >
              <div
                className="h-full bg-accent transition-[width] duration-100"
                style={{ width: `${testing ? pct : 0}%` }}
              />
            </div>
          </div>
          {status?.state === "error" && status.error ? (
            <Banner title="System audio error">{status.error}</Banner>
          ) : null}
          <Button
            variant={testing ? "danger" : "secondary"}
            onClick={() => {
              setError(null);
              const p = testing
                ? native.stopLevelTest("system")
                : native.startLevelTest(saved, "system");
              p.catch((e: unknown) => setError(describeNativeError(e)));
            }}
          >
            {testing ? "Stop test" : "Test system audio level"}
          </Button>
        </>
      ) : null}
    </Card>
  );
}
