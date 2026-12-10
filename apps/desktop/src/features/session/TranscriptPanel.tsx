import type { TranscriptSegment } from "@jugaad/contracts";
import { ArrowDown, PanelLeftClose, Pencil } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "../../components/ui/button";
import { EmptyState } from "../../components/ui/misc";
import { cn, formatClock } from "../../lib/utils";
import { usePrefs } from "../../store/prefs";
import { useSession } from "../../store/session";
import { sourceLabel, speakerLabel } from "./labels";

function Segment({ seg, draft }: { seg: TranscriptSegment; draft?: boolean }) {
  const editSegment = useSession((s) => s.editSegment);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(seg.text);
  const isCandidate = seg.speaker_label === "candidate";
  return (
    <li className={cn("group rounded-lg px-3 py-2", draft ? "opacity-60" : "hover:bg-raised/60")}>
      <div className="flex items-center gap-2 text-xs text-muted">
        <span className={cn("font-medium", isCandidate ? "text-info" : "text-accent")}>
          {speakerLabel(seg.speaker_label, seg.source)}
        </span>
        <span>· {sourceLabel(seg.source)}</span>
        <span className="font-mono tabular-nums">{formatClock(seg.start_ms)}</span>
        {draft ? <span className="rounded bg-raised px-1">draft</span> : null}
        {seg.edited ? <span className="rounded bg-raised px-1">edited</span> : null}
        {!draft && !editing ? (
          <button
            type="button"
            onClick={() => {
              setText(seg.text);
              setEditing(true);
            }}
            className="ml-auto rounded p-1 opacity-0 hover:bg-surface focus:opacity-100 group-hover:opacity-100"
            aria-label="Edit transcript segment"
          >
            <Pencil className="h-3 w-3" />
          </button>
        ) : null}
      </div>
      {editing ? (
        <form
          className="mt-1 flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (text.trim()) editSegment(seg.segment_id, seg.revision, text.trim());
            setEditing(false);
          }}
        >
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            className="min-h-16 rounded border border-line bg-bg p-2 text-sm"
            aria-label="Corrected transcript text"
            maxLength={4000}
            autoFocus
          />
          <div className="flex gap-2">
            <Button size="sm" type="submit" variant="primary">
              Save
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <p className={cn("mt-0.5 text-sm leading-relaxed", draft && "italic")}>{seg.text}</p>
      )}
    </li>
  );
}

export function TranscriptPanel() {
  const view = useSession((s) => s.view);
  const toggle = usePrefs((s) => s.toggleTranscript);
  const scroller = useRef<HTMLDivElement>(null);
  const [nearBottom, setNearBottom] = useState(true);
  const [seenCount, setSeenCount] = useState(0);
  const countRef = useRef(0);
  const nearRef = useRef(true);
  const allFinals = view
    ? view.segmentOrder.map((id) => view.segments[id]).filter((s): s is TranscriptSegment => !!s)
    : [];
  // Mic lines that repeat the call audio (speaker echo, no headphones) are hidden.
  const finals = allFinals.filter((s) => s.echo_of == null);
  const echoes = allFinals.length - finals.length;
  const partials = view ? Object.values(view.partials) : [];
  const count = finals.length + partials.length;
  const lastText = partials.at(-1)?.text ?? finals.at(-1)?.text ?? "";

  useEffect(() => {
    countRef.current = count;
  }, [count]);

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const onScroll = () => {
      const near = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
      // Everything visible up to the moment the user leaves (or returns to) the bottom is "seen".
      if (near || nearRef.current) setSeenCount(countRef.current);
      nearRef.current = near;
      setNearBottom(near);
    };
    el.addEventListener("scroll", onScroll);
    return () => el.removeEventListener("scroll", onScroll);
  }, []);

  // Auto-scroll only when the user is already near the bottom (DOM-only effect).
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && count > 0 && nearRef.current) el.scrollTop = el.scrollHeight;
  }, [count, lastText]);
  const unseen = !nearBottom && count > seenCount;

  return (
    <>
      <div className="flex items-center justify-between border-b border-line px-4 py-2">
        <h2 className="text-sm font-semibold">Transcript</h2>
        <Button size="icon" variant="ghost" onClick={toggle} aria-label="Collapse transcript">
          <PanelLeftClose className="h-4 w-4" />
        </Button>
      </div>
      <div ref={scroller} className="relative flex-1 overflow-y-auto p-2" aria-live="off">
        {count === 0 ? (
          <div className="p-4">
            <EmptyState
              title="No transcript yet"
              body="Start the session with an audio source or the simulated interviewer. Typed questions work without a transcript."
            />
          </div>
        ) : (
          <ul className="space-y-0.5">
            {finals.map((s) => (
              <Segment key={`${s.segment_id}:${s.revision}`} seg={s} />
            ))}
            {partials.map((s) => (
              <Segment key={s.segment_id} seg={s} draft />
            ))}
          </ul>
        )}
        {echoes > 0 && (
          <p className="px-2 pt-2 text-xs text-muted">
            {echoes} microphone {echoes === 1 ? "line" : "lines"} hidden: the mic picked up the call
            from your speakers. Headphones avoid this.
          </p>
        )}
      </div>
      {unseen ? (
        <div className="flex justify-center border-t border-line p-1">
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              const el = scroller.current;
              if (el) el.scrollTop = el.scrollHeight;
            }}
          >
            <ArrowDown className="h-3 w-3" aria-hidden /> New transcript below
          </Button>
        </div>
      ) : null}
    </>
  );
}
