# ADR 0008 — Mock STT reports audio statistics, never invented words

Status: accepted (2026-12-08)

## Context
In mock mode, real microphone audio still reaches the backend (from M2 on). Fake transcripts would be fabricated functionality.

## Decision
`FakeStt` emits finals like `[mock STT — no transcription] 2.0 s of audio, peak -18.3 dBFS`. The transport and metering then show the real signal while it stays obvious that nothing was transcribed. The scripted dialogue comes only from the explicit `simulated` source, which is labelled "Simulated (mock)" in the UI.

## Consequences
Real transcription needs real mode with a configured Deepgram key (M3).
