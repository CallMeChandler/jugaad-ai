/**
 * Binary PCM audio frame v1 — mirror of services/api/app/contracts/audio_frame.py.
 * 24-byte little-endian header; see that module for the field table.
 */

export const FRAME_HEADER_SIZE = 24;
export const FRAME_VERSION = 1;
export const FORMAT_PCM_S16LE_16K_MONO = 1;
export const MAX_FRAME_PAYLOAD_BYTES = 8192;
export const FLAG_DISCONTINUITY = 0x01;

export type FrameSource = "mic" | "system";

const SOURCE_CODES: Record<FrameSource, number> = { mic: 0, system: 1 };
const CODE_SOURCES: Record<number, FrameSource> = { 0: "mic", 1: "system" };

export interface AudioFrame {
  source: FrameSource;
  sequence: number;
  /** Microseconds on the monotonic capture clock. */
  timestampUs: bigint;
  flags: number;
  payload: Uint8Array;
}

export class FrameError extends Error {}

export function encodeFrame(frame: AudioFrame): Uint8Array {
  const len = frame.payload.byteLength;
  if (len % 2 !== 0 || len > MAX_FRAME_PAYLOAD_BYTES)
    throw new FrameError("invalid payload length");
  const out = new Uint8Array(FRAME_HEADER_SIZE + len);
  const view = new DataView(out.buffer);
  out[0] = 0x4a;
  out[1] = 0x41;
  view.setUint8(2, FRAME_VERSION);
  view.setUint8(3, SOURCE_CODES[frame.source]);
  view.setUint8(4, FORMAT_PCM_S16LE_16K_MONO);
  view.setUint8(5, frame.flags & 0xff);
  view.setUint16(6, 0, true);
  view.setUint32(8, frame.sequence >>> 0, true);
  view.setBigUint64(12, frame.timestampUs, true);
  view.setUint32(20, len, true);
  out.set(frame.payload, FRAME_HEADER_SIZE);
  return out;
}

export function decodeFrame(data: Uint8Array): AudioFrame {
  if (data.byteLength < FRAME_HEADER_SIZE) throw new FrameError("frame shorter than header");
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
  if (data[0] !== 0x4a || data[1] !== 0x41) throw new FrameError("bad magic");
  if (view.getUint8(2) !== FRAME_VERSION) throw new FrameError("unsupported version");
  const source = CODE_SOURCES[view.getUint8(3)];
  if (source === undefined) throw new FrameError("unknown source");
  if (view.getUint8(4) !== FORMAT_PCM_S16LE_16K_MONO) throw new FrameError("unsupported format");
  if (view.getUint16(6, true) !== 0) throw new FrameError("reserved bits set");
  const len = view.getUint32(20, true);
  if (len % 2 !== 0 || len > MAX_FRAME_PAYLOAD_BYTES)
    throw new FrameError("invalid payload length");
  if (data.byteLength !== FRAME_HEADER_SIZE + len) throw new FrameError("length mismatch");
  return {
    source,
    flags: view.getUint8(5),
    sequence: view.getUint32(8, true),
    timestampUs: view.getBigUint64(12, true),
    payload: data.slice(FRAME_HEADER_SIZE),
  };
}
