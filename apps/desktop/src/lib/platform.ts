/**
 * What native capture this install supports, as reported by the desktop binary
 * (`platform_info`). "untested" is shown as such — never as working.
 */
import { useQuery } from "@tanstack/react-query";

import { isTauri, native } from "./native";

export type SupportStatus = "available" | "untested" | "unavailable";

export interface PlatformCapability {
  status: SupportStatus;
  method: string;
  detail: string;
}

export interface PlatformCapabilities {
  microphone: PlatformCapability;
  system_audio: PlatformCapability;
  screenshot: PlatformCapability;
}

export interface PlatformInfo {
  os: string;
  arch: string;
  capture_backends: string[];
  capabilities: PlatformCapabilities;
  /** Linux desktop family from the desktop binary; absent/null elsewhere. */
  desktop?: "kde" | "gnome" | "other" | null;
}

/** The browser preview has no native capture; only the browser's own screen picker. */
export function browserPreviewInfo(): PlatformInfo {
  const picker = typeof navigator !== "undefined" && !!navigator.mediaDevices?.getDisplayMedia;
  return {
    os: "browser",
    arch: "",
    desktop: null,
    capture_backends: [],
    capabilities: {
      microphone: {
        status: "unavailable",
        method: "none",
        detail: "Microphone capture needs the desktop app.",
      },
      system_audio: {
        status: "unavailable",
        method: "none",
        detail: "System-audio capture needs the desktop app.",
      },
      screenshot: picker
        ? {
            status: "available",
            method: "browser_display_media",
            detail: "Your browser asks what to share; one frame is taken, then sharing stops.",
          }
        : {
            status: "unavailable",
            method: "none",
            detail: "This browser cannot capture the screen. Choose an image file instead.",
          },
    },
  };
}

let cached: Promise<PlatformInfo> | null = null;

export function platformInfo(): Promise<PlatformInfo> {
  if (!isTauri()) return Promise.resolve(browserPreviewInfo());
  cached ??= native.platformInfo().catch((e: unknown) => {
    cached = null;
    throw e;
  });
  return cached;
}

export function usePlatform() {
  return useQuery({ queryKey: ["platform"], queryFn: platformInfo, staleTime: Infinity });
}

export const SUPPORT_LABEL: Record<SupportStatus, string> = {
  available: "Available",
  untested: "Not yet tested on this OS",
  unavailable: "Unavailable",
};
