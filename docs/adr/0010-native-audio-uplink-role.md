# ADR 0010 — Native audio uses its own WebSocket with `role: "audio"`

Status: accepted (2026-12-08)

## Context
Capture runs in Rust (cpal), while session control and the event stream live in the webview. Routing PCM through the webview IPC would add copies and latency. Giving Rust the full control socket would duplicate event handling.

## Decision
- The webview requests a second one-use ticket and passes it with the realtime URL to `start_capture`.
- Rust authenticates with `session.auth {ticket, role: "audio"}` and confirms with a ping/pong. It then streams binary frames (v1 header) plus a ping every 15 s.
- The server treats the audio role as frames-only:
  - no event-log stream;
  - control events are refused with `forbidden_for_role`;
  - the connection doesn't count toward presence, so closing it never flips the session to RECONNECTING.
- Rust validates the URL before connecting:
  - `ws://` is allowed to loopback only; `wss://` only to hosts in the build-time `JUGAAD_DESKTOP_WSS_HOSTS` allowlist;
  - the path must be `/v1/realtime/<session uuid>`;
  - no credentials, query or fragment.

  A compromised webview therefore can't redirect microphone audio elsewhere.
- The uplink authenticates *before* the device opens. If the server refuses, the mic is never opened.

## Consequences
Two sockets per live session. If the uplink dies, capture stops, the device is released, and the UI shows a retry banner.
