import { Badge, Banner, Card, Spinner } from "../../components/ui/misc";
import { describeNativeError } from "../../lib/native";
import { SUPPORT_LABEL, usePlatform, type PlatformCapability } from "../../lib/platform";

const ROWS: { key: "microphone" | "system_audio" | "screenshot"; label: string }[] = [
  { key: "microphone", label: "Microphone" },
  { key: "system_audio", label: "System audio" },
  { key: "screenshot", label: "Screen snapshot" },
];

const TONE = { available: "accent", untested: "warn", unavailable: "neutral" } as const;

function Row({ label, cap }: { label: string; cap: PlatformCapability }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-2 py-2">
      <dt className="text-sm font-medium">{label}</dt>
      <dd className="flex max-w-md flex-col items-end gap-1 text-right">
        <Badge tone={TONE[cap.status]}>{SUPPORT_LABEL[cap.status]}</Badge>
        <span className="text-xs text-muted">{cap.detail}</span>
      </dd>
    </div>
  );
}

export function PlatformSupportCard() {
  const platform = usePlatform();
  return (
    <Card className="p-5">
      <h2 className="font-semibold">Platform support</h2>
      <p className="mt-1 text-sm text-muted">
        What this install can capture. “Not yet tested” features are built but have not been
        verified on real hardware for this operating system; report problems before relying on them.
        Typing questions and choosing image files always work.
      </p>
      {platform.isLoading ? (
        <Spinner label="Checking platform" />
      ) : platform.isError || !platform.data ? (
        <div className="mt-3">
          <Banner title="Could not read platform support">
            {describeNativeError(platform.error)}
          </Banner>
        </div>
      ) : (
        <>
          <dl className="mt-3 divide-y divide-line">
            {ROWS.map((r) => (
              <Row key={r.key} label={r.label} cap={platform.data.capabilities[r.key]} />
            ))}
          </dl>
          <p className="mt-2 text-xs text-muted">
            {platform.data.os === "browser"
              ? "Browser preview"
              : `${platform.data.os} · ${platform.data.arch}`}
          </p>
        </>
      )}
    </Card>
  );
}
