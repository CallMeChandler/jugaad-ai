import type { SessionStatus } from "@jugaad/contracts";
import { useEffect, useState } from "react";

import { formatClock } from "../../lib/utils";

export function SessionTimer({
  startedAt,
  endedAt,
  status,
}: {
  startedAt: string | null;
  endedAt: string | null;
  status: SessionStatus;
}) {
  const [now, setNow] = useState(Date.now);
  const finished = status === "ended" || status === "failed";
  useEffect(() => {
    if (!startedAt || finished) return;
    const interval = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(interval);
  }, [startedAt, finished]);

  // Elapsed measures wall time since Start, including pauses. The plan meter tracks audio usage.
  const start = startedAt ? Date.parse(startedAt) : NaN;
  const stop = finished ? (endedAt ? Date.parse(endedAt) : NaN) : now;
  const value =
    status === "created" || status === "ready"
      ? "00:00"
      : Number.isFinite(start) && Number.isFinite(stop)
        ? formatClock(stop - start)
        : "—";

  return (
    <div className="session-time" title="Elapsed session time, including pauses">
      <span className="session-time__label">Elapsed</span>
      <span role="timer" aria-label="Elapsed time" className="fare-meter font-mono tabular-nums">
        {value}
      </span>
    </div>
  );
}
