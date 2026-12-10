# Native capture: hardware test matrix

Status key:
- **Passed** means run on real hardware, with the evidence recorded in `docs/STATUS.md`.
- **Partial** means part of the path was exercised.
- **Untested** means implemented but never run on that OS.
- **N/A** means not applicable.

Only rows marked Passed may be described as working. The app reports the same states at runtime (Settings → Platform support; `platform_info.capabilities`).

Last updated 2026-12-08. Only one Linux machine has been available: Garuda/Arch, KDE Plasma on Wayland, PipeWire 1.6.12, x86_64.

## Matrix

| # | Feature | Linux (x86_64, PipeWire) | Windows 10/11 x64 | macOS 14.2+ arm64 | macOS 14.2+ x64 |
|---|---|---|---|---|---|
| 1 | Build release binary | Passed (`tauri build --no-bundle`) | Untested (CI written, never run) | Untested | Untested |
| 2 | Installer builds | deb + rpm **Passed** (built, metadata inspected); AppImage untested | NSIS/MSI untested | app/dmg untested | app/dmg untested |
| 3 | Installer installs, app launches, uninstalls cleanly | Untested (needs sudo) | Untested | Untested | Untested |
| 4 | Mic device list | Passed (`capture_probe list`) | Untested | Untested | Untested |
| 5 | Mic level test (Settings) | Passed via probe; in-webview untested | Untested | Untested | Untested |
| 6 | Mic → backend uplink, pause releases device | Passed (`native_uplink_smoke.py`) | Untested | Untested | Untested |
| 7 | OS mic permission prompt and denial message | N/A (no OS prompt) | Untested (Settings → Privacy → Microphone) | Untested (TCC prompt, `NSMicrophoneUsageDescription`) | Untested |
| 8 | System-audio source list | Passed (monitor of a private null sink) | Untested (output devices listed as loopback) | Untested | Untested |
| 9 | System-audio capture of a test tone | Passed (spike test, private null sink) | Untested (WASAPI loopback) | Untested (CoreAudio process tap, 14.6+) | Untested |
| 10 | System audio in an authorized-live session in the GUI | Passed 2026-12-09 (user-run: Google Meet on laptop speakers, PipeWire 1.6.12 monitor; interviewer lines transcribed as other participants, questions detected and answered with real providers). Without headphones the mic duplicated the call audio: now flagged as echo and hidden | Untested | Untested | Untested |
| 11 | Screenshot | Partial (fake portal on a private bus; real KDE portal untested) | Untested (WebView2 `getDisplayMedia`) | Untested (WKWebView `getDisplayMedia`; may be unsupported) | Untested |
| 12 | Capture indicator matches device state | Partial (unit-tested; GUI untested) | Untested | Untested | Untested |
| 13 | Device unplug while capturing | Untested | Untested | Untested | Untested |
| 14 | 30-minute session: no drops, no memory growth | Untested | Untested | Untested | Untested |
| 15 | Quit while capturing releases devices | Passed for the engine (probe); GUI untested | Untested | Untested | Untested |

## Procedures

Run them as a person at the machine, never through remote automation that could capture someone else's audio or screen. Use synthetic audio (a tone or a test clip) and a dedicated test output where possible. Record the OS build, the audio devices and the app commit for each run in `docs/STATUS.md`.

### All OSes
- **Rows 1–3: build and install.**
  1. Download that OS's `desktop-package` workflow artifact.
  2. Check its hash against `SHA256SUMS.txt`.
  3. Install, launch, and check that Settings → Platform support shows the expected states.
  4. Quit, uninstall, and confirm nothing is left running.
- **Rows 4–6: microphone.**
  1. In Settings → Audio devices, pick the built-in mic and run *Test microphone*. The meter should move with speech and stop when stopped.
  2. Start a Practice session with mic consent and choose the mic. Mock STT should report the seconds received and the peak level.
  3. Pause. The OS mic-in-use indicator must turn off: the orange dot on macOS, the taskbar mic icon on Windows.
- **Row 13: device unplug.** Unplug a USB mic while capturing. Expect a visible capture error and the indicator off, not a hang or a crash.
- **Row 14: long session.** Run 30 minutes with the simulated interviewer and the mic on. Note `frames_dropped` in the status, and process memory at the start and at the end.

### Windows
- **Row 7: mic permission.**
  1. Turn off Settings → Privacy & security → Microphone → *Let desktop apps access your microphone*.
  2. Starting the mic must fail with a clear message, not silence.
  3. Turn it back on.
- **Rows 8–9: system audio.**
  1. Play a test tone on the chosen output (for example headphones).
  2. In Settings → System audio, select that output and run the level test. The meter should show the tone; muting the tone should drop the meter.
  3. Confirm that only that output's audio is captured: tone on a different output → no level.
- **Row 11: screenshot.**
  1. In a practice session, choose Screenshot → *Capture screen…*. The WebView2 picker should appear, and cancelling should capture nothing.
  2. If no picker appears, record "unavailable" and change `platform.rs` to `Unavailable` for Windows.

### macOS
- **Row 7: mic permission.**
  1. On first mic use, the TCC prompt must show our usage string.
  2. Deny it. The app must report permission denied.
  3. Re-enable it in System Settings → Privacy & Security → Microphone.
- **Rows 8–9: system audio (macOS 14.6+).**
  1. Select an output and run the level test with a tone playing. Expect a system-audio recording permission prompt.
  2. Record whether `NSAudioCaptureUsageDescription` appeared in it. That resolves the open question in SIGNING.md.
  3. Deny the permission and confirm a clear error.
  4. On 14.2–14.5, expect a visible error rather than a crash.
- **Row 11: screenshot.** As on Windows. WKWebView support for `getDisplayMedia` is not confirmed. If it fails, mark macOS screenshot `Unavailable` in `platform.rs` and keep file choice and paste.

## When a row passes

1. Update this table and record the evidence in STATUS.
2. Change the status for that OS in `apps/desktop/src-tauri/src/platform.rs` from `Untested` to `Available`, and add a test.
3. Never flip a status without the evidence.

## Presenter view and selected displays

1. Start a desktop practice coaching session with the mock provider and a synthetic question. Open **Presenter view**. Verify that the selected question and answer appear and that selecting another question updates the companion.
2. In a private test call, select **Share virtual screen** from the KDE picker. Move a window with synthetic presentation content to that screen. Verify the participant view shows the presentation and that the Jugaad windows remain on the physical screen.
3. Select the physical display in a second test share. Verify that the companion behaves like a regular visible window on the selected display.
4. Close and reopen the companion. End the session with it open and confirm the companion closes. Repeat by closing the main window.

On Windows and macOS, test the companion and a meeting app’s normal monitor or window selection. The virtual screen procedure is specific to KDE Plasma Wayland. Record the OS, compositor, capture app and selected source in [STATUS.md](STATUS.md).

## Same-display Presenter privacy

1. Use a mock authorized-live session and synthetic questions in a private test call. Check that the dedicated privacy flow requires the separate organiser attestation.
2. Open the privacy preview and confirm that its test card is visible locally. Check that the main session displays its ordinary capture controls and no generated answer content.
3. With the physical display selected, inspect the audience view. Check that other screen content is present before checking for the test card. Repeat for each supported OS, compositor, meeting app and capture method.
4. Confirm the preview in Jugaad and request a mock answer. Check that the local Presenter shows it and that the audience view contains no answer. Repeat after redacting, closing Presenter, and ending the session. Restoring ordinary answer display requires a deliberate user action.
5. Exercise an unsupported capture path with the synthetic card. It should remain possible to stop the privacy flow while keeping the answers redacted.
