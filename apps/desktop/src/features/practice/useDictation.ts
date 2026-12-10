/**
 * Optional voice answers for a mock interview: the candidate's microphone is
 * transcribed through the session's realtime connection and offered as a draft.
 * Nothing is inserted into the answer until the candidate chooses to.
 *
 *   begin → connect (once), start or resume the mic source
 *   end   → pause (the native device is released)
 *   leave → pause and disconnect
 *
 * Desktop app only (native capture); requires recorded mic consent for the session.
 */
import type { TranscriptSegment } from "@jugaad/contracts";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { isTauri } from "../../lib/native";
import { useSession } from "../../store/session";
import { useNativeCapture, type NativeCapture } from "../session/useNativeCapture";

export interface Dictation {
  available: boolean;
  wanted: boolean;
  status: string | null;
  native: NativeCapture;
  /** Final microphone segments not yet inserted or discarded. */
  draft: TranscriptSegment[];
  interim: string | null;
  error: string | null;
  begin: () => void;
  end: () => void;
  consume: (ids: string[]) => void;
}

export function useDictation(sessionId: string): Dictation {
  const available = isTauri();
  const { view, conn, connDetail, open, start, pause, resume, lastCommandError } = useSession();
  const ours = view?.sessionId === sessionId ? view : null;
  const state = ours?.state ?? null;
  const native = useNativeCapture(sessionId, state, "mic");
  const [wanted, setWanted] = useState(false);
  const [consumed, setConsumed] = useState<ReadonlySet<string>>(() => new Set());
  const sent = useRef<string | null>(null);

  // Drive the server session toward what the candidate asked for.
  useEffect(() => {
    if (!wanted || !state || conn !== "open") return;
    const key = `${state.status}`;
    if (sent.current === key) return;
    if (state.status === "ready") {
      sent.current = key;
      start(["mic"]);
    } else if (state.status === "paused") {
      sent.current = key;
      resume();
    }
  }, [wanted, state, conn, start, resume]);

  useEffect(() => {
    if (wanted || !state || state.status !== "running") return;
    pause();
  }, [wanted, state, pause]);

  // Leaving the page releases the microphone and the connection.
  useEffect(
    () => () => {
      const s = useSession.getState();
      if (s.view?.sessionId === sessionId) {
        if (s.view.state?.status === "running") s.pause();
        s.close();
      }
    },
    [sessionId],
  );

  const begin = useCallback(() => {
    if (!available) return;
    sent.current = null;
    setWanted(true);
    if (useSession.getState().view?.sessionId !== sessionId) open(sessionId);
  }, [available, open, sessionId]);

  const end = useCallback(() => {
    sent.current = null;
    setWanted(false);
  }, []);

  const consume = useCallback(
    (ids: string[]) => setConsumed((cur) => new Set([...cur, ...ids])),
    [],
  );

  const draft = useMemo(() => {
    if (!ours) return [];
    return ours.segmentOrder
      .map((id) => ours.segments[id])
      .filter(
        (s): s is TranscriptSegment =>
          s !== undefined && s.source === "mic" && !consumed.has(s.segment_id),
      );
  }, [ours, consumed]);

  const interim = useMemo(() => {
    if (!ours) return null;
    const partial = Object.values(ours.partials).find((p) => p.source === "mic");
    return partial?.text ?? null;
  }, [ours]);

  const error =
    native.error ??
    lastCommandError ??
    (wanted && (conn === "refused" || conn === "offline" || conn === "closed")
      ? (connDetail ?? "Disconnected.")
      : null);

  return {
    available,
    wanted,
    status: state?.status ?? null,
    native,
    draft,
    interim,
    error,
    begin,
    end,
    consume,
  };
}
