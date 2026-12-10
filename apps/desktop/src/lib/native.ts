/**
 * Bridge to the Rust desktop commands (src-tauri). Native commands require the
 * desktop app, and capture is never simulated in the browser preview.
 */
import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";

import type { PlatformInfo } from "./platform";

export function isTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

export interface AudioDevice {
  id: string;
  name: string;
  is_default: boolean;
  kind: "input" | "monitor";
}

export interface CaptureStatus {
  state: "idle" | "testing" | "capturing" | "paused" | "error";
  source: "mic" | "system" | null;
  device: string | null;
  level_dbfs: number | null;
  frames_sent: number;
  frames_dropped: number;
  error: string | null;
}

/** Rust commands reject with `{ code, message }` (see src-tauri/src/error.rs). */
export interface NativeErrorBody {
  code: string;
  message: string;
}

function isNativeErrorBody(e: unknown): e is NativeErrorBody {
  return (
    typeof e === "object" &&
    e !== null &&
    typeof (e as Record<string, unknown>).code === "string" &&
    typeof (e as Record<string, unknown>).message === "string"
  );
}

export function describeNativeError(e: unknown): string {
  if (isNativeErrorBody(e)) return e.message;
  if (e instanceof Error) return e.message;
  return typeof e === "string" ? e : "Unknown native error.";
}

export class NativeUnavailableError extends Error {
  constructor() {
    super("Native capture requires the Jugaad desktop app.");
  }
}

async function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (!isTauri()) throw new NativeUnavailableError();
  return invoke<T>(cmd, args);
}

export type CaptureSource = "mic" | "system";

/** Result of a user-initiated portal screenshot (the desktop's own dialog). */
export interface NativeScreenshot {
  /** Where the desktop saved the file; Jugaad never deletes it. */
  path: string;
  mime: "image/png" | "image/jpeg" | "image/webp";
  data_base64: string;
}

export type KeyProvider = "openai" | "anthropic";

/** OS credential-store state for the user's own AI keys (keys themselves never listed). */
export interface ByokKeyStatus {
  store_available: boolean;
  saved: KeyProvider[];
}

export type TrayHideResult =
  { status: "hidden" } | { status: "unavailable" | "error"; reason: string };

const STATUS_EVENT: Record<CaptureSource, string> = {
  mic: "capture://status",
  system: "capture://system-status",
};

export const native = {
  platformInfo: () => call<PlatformInfo>("platform_info"),
  hideMainToTray: () => call<TrayHideResult>("hide_main_to_tray"),
  listDevices: () => call<AudioDevice[]>("list_audio_devices"),
  /** Outputs whose sound can be captured: Linux monitors, Windows/macOS loopback outputs. */
  listSystemSources: () => call<AudioDevice[]>("list_system_audio_sources"),
  startLevelTest: (deviceId: string | null, source: CaptureSource = "mic") =>
    call<null>("start_level_test", { deviceId, source }),
  stopLevelTest: (source: CaptureSource = "mic") => call<null>("stop_level_test", { source }),
  startCapture: (args: {
    source: CaptureSource;
    deviceId: string | null;
    wsUrl: string;
    ticket: string;
    sessionId: string;
  }) => call<null>("start_capture", args),
  pauseCapture: (source: CaptureSource = "mic") => call<null>("pause_capture", { source }),
  resumeCapture: (source: CaptureSource = "mic") => call<null>("resume_capture", { source }),
  stopCapture: (source: CaptureSource = "mic") => call<null>("stop_capture", { source }),
  captureStatus: (source: CaptureSource = "mic") =>
    call<CaptureStatus>("capture_status", { source }),
  onCaptureStatus: async (
    fn: (s: CaptureStatus) => void,
    source: CaptureSource = "mic",
  ): Promise<UnlistenFn> => {
    if (!isTauri()) return () => undefined;
    return listen<CaptureStatus>(STATUS_EVENT[source], (e) => fn(e.payload));
  },
  /** Opens the desktop's screenshot dialog; rejects with code "cancelled" if the user cancels. */
  takeScreenshot: () => call<NativeScreenshot>("take_screenshot"),
  /** Own-key storage in the OS keyring (Keychain / Credential Manager / Secret Service). */
  byokKeyStatus: () => call<ByokKeyStatus>("byok_key_status"),
  byokKeySave: (provider: KeyProvider, key: string) =>
    call<null>("byok_key_save", { provider, key }),
  /** Read only at the moment the user attaches the key to one session. */
  byokKeyRead: (provider: KeyProvider) => call<string>("byok_key_read", { provider }),
  byokKeyDelete: (provider: KeyProvider) => call<null>("byok_key_delete", { provider }),
};

export function nativeErrorCode(e: unknown): string | null {
  return isNativeErrorBody(e) ? e.code : null;
}
