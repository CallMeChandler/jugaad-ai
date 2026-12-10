# ADR 0011 — Capture buffering: drop-newest with discontinuity flag; 300 ms warm-up discard

Status: accepted (2026-12-08)

## Context
The audio callback must never block. Consumers (resampler, network) can stall. Hardware measurement on the Linux dev host (ALC236 via PipeWire) showed the first 100–200 ms after opening a stream contained a full-scale transient, then digital silence. The server-side mock STT reported it as a −0 dBFS peak.

## Decision
- Bounded queues: callback → DSP is 128 chunks; DSP → uplink is 50 frames (5 s).
  - On a full DSP queue the callback drops the chunk and counts it.
  - On a full uplink queue the DSP drops the *newest* frame (tokio mpsc can't evict the oldest) and counts it.
  - Either case sets the discontinuity flag on the next frame. Dropped frames still consume sequence numbers.
- The server reports flagged frames as `audio.gap` with reason `client_discontinuity`, a new contract enum value. Pause/resume also sets the flag.
- Each stream open discards the first 3 × 100 ms frames. They aren't sent, metered or shown on the meter, and timestamps still advance.
- Level is `null` until the first real frame, not 0 dBFS.

## Consequences
Up to 300 ms of speech at stream start is discarded, which is documented. Overload loses the newest audio rather than the oldest. The gap is always marked; nothing is fabricated.
