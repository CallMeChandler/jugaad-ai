/**
 * Run-code context and language mapping, without the API client, so read-only views
 * (the presenter window) can render Markdown without loading network code.
 */
import { createContext, useContext } from "react";

export type RunLanguage = "python" | "cpp" | "java" | "javascript";

const ALIASES: Record<string, RunLanguage> = {
  python: "python",
  py: "python",
  python3: "python",
  cpp: "cpp",
  "c++": "cpp",
  cc: "cpp",
  java: "java",
  javascript: "javascript",
  js: "javascript",
  node: "javascript",
};

/** Map a fenced-code language tag to a runnable language, or null. */
export function runnableLanguage(tag: string): RunLanguage | null {
  return ALIASES[tag.toLowerCase()] ?? null;
}

export interface RunCodeApi {
  open: (language: RunLanguage, code: string) => void;
}

export const RunCodeContext = createContext<RunCodeApi | null>(null);

/** Null outside a session: code blocks then show no Run button. */
export function useRunCode(): RunCodeApi | null {
  return useContext(RunCodeContext);
}
