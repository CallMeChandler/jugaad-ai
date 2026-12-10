/**
 * Ways the user can pick a screenshot. Every path starts from an explicit click
 * (or paste) and ends in a preview the user must confirm; nothing is captured
 * in the background or on a schedule.
 *
 *  - Desktop app (Linux): the desktop's own screenshot dialog via the portal.
 *  - Desktop app (Windows/macOS): the webview's own screen picker (untested).
 *  - Browser preview: getDisplayMedia (the browser's own picker), one frame,
 *    tracks stopped immediately.
 *  - Anywhere: choose an image file, or paste an image.
 */
import { isTauri, nativeErrorCode, describeNativeError, native } from "./native";
import { platformInfo } from "./platform";

export const MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024;
export const SNAPSHOT_TYPES = ["image/png", "image/jpeg", "image/webp"] as const;

export interface PickedImage {
  blob: Blob;
  /** Shown in the preview so the user knows where the image came from. */
  origin: "screen" | "file" | "paste";
  /** Set when the desktop saved a copy (portal); Jugaad never deletes it. */
  savedPath?: string;
}

export class SnapshotPickError extends Error {
  constructor(
    message: string,
    readonly cancelled = false,
  ) {
    super(message);
  }
}

export function validateImageBlob(blob: Blob): string | null {
  if (!(SNAPSHOT_TYPES as readonly string[]).includes(blob.type))
    return "Choose a PNG, JPEG or WebP image.";
  if (blob.size === 0) return "The image is empty.";
  if (blob.size > MAX_SNAPSHOT_BYTES) return "Images are limited to 8 MB.";
  return null;
}

function base64ToBlob(data: string, mime: string): Blob {
  const bin = atob(data);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Blob([bytes], { type: mime });
}

export function canCaptureScreen(): boolean {
  if (isTauri()) return true; // portal on Linux; the webview picker elsewhere, which reports clearly if missing
  return typeof navigator !== "undefined" && !!navigator.mediaDevices?.getDisplayMedia;
}

async function captureViaDisplayMedia(): Promise<Blob> {
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
  } catch (e) {
    const name = e instanceof DOMException ? e.name : "";
    if (name === "NotAllowedError" || name === "AbortError")
      throw new SnapshotPickError(
        "Screen sharing was cancelled or denied. Nothing was captured.",
        true,
      );
    throw new SnapshotPickError(
      "This browser cannot capture the screen. Choose an image file instead.",
    );
  }
  try {
    const video = document.createElement("video");
    video.muted = true;
    video.srcObject = stream;
    await video.play();
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d")?.drawImage(video, 0, 0);
    video.pause();
    const blob = await new Promise<Blob | null>((r) => canvas.toBlob(r, "image/png"));
    if (!blob) throw new SnapshotPickError("Could not read the captured frame.");
    return blob;
  } finally {
    // One frame only: stop sharing immediately so the browser's indicator goes away.
    stream.getTracks().forEach((t) => t.stop());
  }
}

/** Ask the OS/browser for a screenshot the user selects. */
export async function captureScreen(): Promise<PickedImage> {
  // The native portal path exists on Linux only; elsewhere the desktop webview's own
  // screen picker is used (untested on Windows/macOS; see Settings → Platform support).
  if (isTauri() && (await platformInfo()).capabilities.screenshot.method === "xdg_portal") {
    try {
      const shot = await native.takeScreenshot();
      return {
        blob: base64ToBlob(shot.data_base64, shot.mime),
        origin: "screen",
        savedPath: shot.path,
      };
    } catch (e) {
      throw new SnapshotPickError(describeNativeError(e), nativeErrorCode(e) === "cancelled");
    }
  }
  return { blob: await captureViaDisplayMedia(), origin: "screen" };
}

export function imageFromClipboard(data: DataTransfer | null): Blob | null {
  if (!data) return null;
  for (const item of Array.from(data.items)) {
    if (item.kind === "file" && item.type.startsWith("image/")) return item.getAsFile();
  }
  return null;
}
