# ADR 0007 — System-audio speech is labelled "unknown", not "interviewer"

Status: accepted (2026-12-08)

## Context
System audio can contain the interviewer, other panelists or unrelated audio. Without diarization the speaker can't be known.

## Decision
- Microphone segments are labelled `candidate`.
- System-audio segments are labelled `unknown` until a diarization or real-provider speaker signal exists. The simulated source labels speakers from fixtures.
- The question detector runs on every non-candidate segment.

## Consequences
The UI never claims identity it can't know. The detector may consider non-interviewer speech, and duplicate and chatter suppression reduce the noise.
