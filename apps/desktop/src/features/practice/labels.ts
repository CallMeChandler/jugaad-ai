import type { PracticeTrack, QuestionKind } from "@jugaad/contracts";

export const TRACKS: { value: PracticeTrack; label: string }[] = [
  { value: "general", label: "Software engineer" },
  { value: "backend", label: "Backend engineer" },
  { value: "data", label: "Data / ML engineer" },
  { value: "manager", label: "Engineering manager" },
];

export const KIND_LABELS: Record<QuestionKind, string> = {
  personal: "Introduction",
  behavioral: "Behavioral",
  technical: "Technical",
  coding: "Coding",
  system_design: "System design",
  other: "Other",
};

export function trackLabel(track: PracticeTrack): string {
  return TRACKS.find((t) => t.value === track)?.label ?? track;
}

export function formatSeconds(total: number): string {
  const s = Math.max(0, Math.floor(total));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
