/**
 * Keeps one native capture (microphone or system audio) in step with the server
 * session state. One instance per source; each has its own engine and uplink.
 *
 *   server running + source selected → device open, frames streaming
 *   paused / reconnecting          → device released (cpal stream dropped)
 *   ended / failed / page left     → capture stopped
 *
 * The native uplink authenticates with its own one-use ticket and the
 * `audio` role, so it can only send frames for this session.
 */
import type { SessionState } from "@jugaad/contracts";
import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "../../lib/api";
import { wsUrl } from "../../lib/env";
import {
  describeNativeError,
  isTauri,
  native,
  type CaptureSource,
  type CaptureStatus,
} from "../../lib/native";
import { usePrefs } from "../../store/prefs";

export type NativePhase = "off" | "starting" | "on" | "paused" | "failed";
type Desired = "off" | "on" | "paused";

export interface NativeCapture {
  available: boolean;
  phase: NativePhase;
  status: CaptureStatus | null;
  error: string | null;
  retry: () => void;
}

export function desiredPhase(state: SessionState | null, source: CaptureSource = "mic"): Desired {
  if (!state?.active_sources.includes(source)) return "off";
  if (state.status === "running") return "on";
  if (state.status === "paused" || state.status === "reconnecting") return "paused";
  return "off";
}

export function useNativeCapture(
  sessionId: string,
  state: SessionState | null,
  source: CaptureSource = "mic",
): NativeCapture {
  const available = isTauri();
  const deviceId = usePrefs((p) => (source === "mic" ? p.micDeviceId : p.systemDeviceId));
  const desired = available ? desiredPhase(state, source) : "off";
  const [phase, setPhase] = useState<NativePhase>("off");
  const [status, setStatus] = useState<CaptureStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);
  const phaseRef = useRef<NativePhase>("off");
  const queue = useRef<Promise<void>>(Promise.resolve());

  const set = useCallback((p: NativePhase, err: string | null = null) => {
    phaseRef.current = p;
    setPhase(p);
    setError(err);
  }, []);

  // Native status events (level meter, uplink loss).
  useEffect(() => {
    if (!available) return;
    let unlisten: (() => void) | undefined;
    let live = true;
    void native
      .onCaptureStatus((s) => {
        setStatus(s);
        if (s.state === "error" && s.error && phaseRef.current !== "off") {
          phaseRef.current = "failed";
          setPhase("failed");
          setError(s.error);
        }
      }, source)
      .then((u) => {
        if (live) unlisten = u;
        else u();
      });
    return () => {
      live = false;
      unlisten?.();
    };
  }, [available, source]);

  // Reconcile, serialised so commands never interleave.
  useEffect(() => {
    if (!available) return;
    queue.current = queue.current.then(async () => {
      const cur = phaseRef.current;
      try {
        if (desired === "off") {
          if (cur !== "off") {
            await native.stopCapture(source);
            set("off");
          }
        } else if (cur === "failed") {
          // Wait for an explicit retry (nonce change resets to "off" first).
        } else if (desired === "on" && cur === "off") {
          set("starting");
          const t = await api.connect(sessionId);
          await native.startCapture({
            source,
            deviceId,
            wsUrl: wsUrl(t.ws_path),
            ticket: t.ticket,
            sessionId,
          });
          set("on");
        } else if (desired === "on" && cur === "paused") {
          await native.resumeCapture(source);
          set("on");
        } else if (desired === "paused" && cur === "on") {
          await native.pauseCapture(source);
          set("paused");
        }
      } catch (e) {
        await native.stopCapture(source).catch(() => undefined);
        set("failed", describeNativeError(e));
      }
    });
  }, [available, desired, deviceId, sessionId, nonce, set, source]);

  // Leaving the session page always stops capture: no background capture.
  useEffect(() => {
    if (!available) return;
    return () => {
      queue.current = queue.current.then(async () => {
        await native.stopCapture(source).catch(() => undefined);
      });
      phaseRef.current = "off";
    };
  }, [available, sessionId, source]);

  const retry = useCallback(() => {
    queue.current = queue.current.then(() => {
      if (phaseRef.current === "failed") set("off");
    });
    setNonce((n) => n + 1);
  }, [set]);

  return { available, phase, status, error, retry };
}
