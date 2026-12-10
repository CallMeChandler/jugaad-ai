import type { AudioSource, QuestionKind, SessionMode, SessionStatus } from "@jugaad/contracts";

export function modeLabel(mode: SessionMode): string {
  return {
    practice: "Practice",
    authorized_live: "Authorized live",
    restricted: "Preparation only",
  }[mode];
}

export function statusTone(
  status: SessionStatus,
): "neutral" | "accent" | "danger" | "warn" | "info" {
  switch (status) {
    case "running":
      return "accent";
    case "paused":
    case "reconnecting":
      return "warn";
    case "failed":
      return "danger";
    case "ready":
      return "info";
    default:
      return "neutral";
  }
}

export function sourceLabel(source: AudioSource): string {
  return { mic: "Microphone", system: "System audio", simulated: "Simulated (mock)" }[source];
}

export function questionKindLabel(kind: QuestionKind): string {
  return {
    behavioral: "Behavioral",
    technical: "Technical",
    coding: "Coding",
    system_design: "System design",
    personal: "Personal",
    other: "General",
  }[kind];
}

export function speakerLabel(speaker: string, source: AudioSource): string {
  if (speaker === "unknown" && source === "system") return "Other participants";
  if (speaker === "unknown") return "Unknown speaker";
  return speaker.charAt(0).toUpperCase() + speaker.slice(1);
}

export const STYLE_OPTIONS = [
  { value: "quick", label: "Quick" },
  { value: "detailed", label: "Detailed" },
  { value: "technical", label: "Technical" },
  { value: "code", label: "Code" },
  { value: "star", label: "STAR" },
  { value: "system_design", label: "System design" },
] as const;
