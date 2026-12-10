# ADR 0022 — Cross-platform capture through cpal, with honest per-OS capability states

Status: accepted (2026-12-08)

## Context
M8 asks for Windows and macOS capture adapters, but the only hardware available is one Linux machine. The rules are: never claim a native integration works on an OS where it was not tested, and never guess OS capabilities. There must be no covert capture, and nothing that hides the app from screen sharing.

## Decision
- **One adapter, three backends.** Keep cpal 0.18.2 as the audio layer, already used on Linux via ALSA. Its documentation and source confirm:
  - **Windows:** WASAPI. Opening an *input* stream on an *output* device gives loopback capture of that output.
  - **macOS:** CoreAudio, which needs macOS 14.2+. Input streams on output devices use a CoreAudio process tap (macOS 14.6+).
- **Loopback is narrow.** `audio::use_loopback` allows an output-only device only when the source is `system`. The mic path refuses output devices, so the mic can never silently become loopback. This is unit-tested.
- **System-audio discovery by OS** (`SystemAudioMethod`):
  - Linux keeps PulseAudio monitor sources (ADR 0018).
  - Windows and macOS list output devices as `loopback` entries.
  - Other OSes report `Unavailable`.
- **Explicit capability states.** `platform::capabilities()` returns `available | untested | unavailable`, a method name and a user-facing detail for the microphone, system audio and screenshots.
  - Linux is `available`, the only OS with hardware evidence.
  - Windows and macOS are `untested`.
  - Anything else is `unavailable`.
  - The UI shows these states verbatim: Settings → Platform support, and the system-audio card and new-session switches, which are disabled when unavailable and warn when untested.
- **Screenshots off Linux.** These use the webview's own `getDisplayMedia` picker (user-selected, OS-mediated). The native portal is used only when the reported method is `xdg_portal`. Choosing a file or pasting always works.
- macOS needs privacy strings and an entitlement for the mic under the hardened runtime. See ADR 0023.

## Consequences
- Windows and macOS code paths compile only on those OSes. They are **not compiled locally**: cross-checks from Linux are blocked by `aws-lc-sys` and `objc2-exception-helper` (ADR 0023). CI will be the first compile.
- Moving an OS from `untested` to `available` requires that OS's rows in `docs/HARDWARE_TEST_MATRIX.md` to pass, plus a change in `platform.rs`.
- Loopback captures everything played on the chosen output: no per-app selection and no echo cancellation. This matches Linux.
- WKWebView's `getDisplayMedia` support on macOS is unconfirmed. If it fails, screenshots there become `unavailable`.
