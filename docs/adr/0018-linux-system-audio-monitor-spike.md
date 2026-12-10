# ADR 0018 — Linux system audio via PulseAudio monitor sources (spike)

Status: accepted for Linux alpha (2026-12-08); Windows and macOS not started

## Context
Authorized live sessions need the other participants' audio. ARCHITECTURE.md calls for "OS-supported user-selected sharing/capture"; CLAUDE.md forbids covert or hidden capture.

The development host runs PipeWire 1.6.12 with `pipewire-pulse`. Every output (sink) has a monitor source named `<sink>.monitor`.

cpal 0.18.2 offers two relevant features:
- `pipewire` — needs bindgen and libclang, which are not installed, and installing system packages needs authorization.
- `pulseaudio` — the pure-Rust `pulseaudio` crate, whose `devices()` lists sinks and sources, including monitors.

## Decision
- **Backend.** Enable cpal's `pulseaudio` feature.
- **Microphone path unchanged.** Microphones keep using the ALSA host explicitly (`host_from_id(Alsa)`). Otherwise enabling the feature would silently switch `default_host()` to PulseAudio and change saved mic device IDs.
- **Listing.** `list_system_audio_sources` lists one entry per sink whose `<sink>.monitor` source exists, shown as "Sound playing on: <sink description>", and only those. Microphones are never offered as system audio.
- **Validation.** `source = system` requires an explicit `pulseaudio:<name>.monitor` device id. It is validated before the uplink connects, so a bad request never uses up a ticket. There is no default device: the user picks an output in Settings → System audio.
- **Engines.** There are two independent engines (mic and system), each with:
  - its own one-use `audio`-role uplink;
  - its own status event: `capture://status` or `capture://system-status`.

  Both stop when the app exits.
- **Consent and visibility.**
  - The server still refuses `system` outside authorized live, or without recorded system consent.
  - The new-session dialog now has an explicit system-audio consent checkbox.
  - The session header shows "CAPTURE ON · Microphone + System audio" only while every requested device is really open.
  - Pause releases the device.
- **Settings level test.** It runs on the system engine and never sends audio anywhere.

## Verification (this host)
The opt-in test `tests/system_audio_spike.rs`:
1. loads a **private null sink** `jugaad_spike`, and aborts (restoring the default) if this changes the default output;
2. plays a synthetic 440 Hz tone into it;
3. checks that it is listed;
4. captures its monitor directly (48 kHz stereo, peak 0.500);
5. runs the full engine path: 27 × 100 ms frames tagged `system`, peak 16383 after resampling;
6. unloads the sink.

The user's real outputs were never captured.

## Limitations
- Linux only. It requires a PulseAudio-compatible server (PulseAudio or `pipewire-pulse`). Pure-ALSA systems have no monitor sources.
- A monitor captures **everything** played on that output, including notifications. The UI says so. Per-application capture (PipeWire stream targets via the portal ScreenCast/Camera APIs) is future work.
- Echo: with speakers, the mic also hears the remote side. Headphones are recommended; there is no echo cancellation.
- System-audio capture inside the Tauri app with a real authorized-live session and real STT is **untested end to end**. The engine and device paths above are tested; the server path for `system` frames is covered by the existing backend tests.
- Windows (WASAPI loopback) and macOS (ScreenCaptureKit audio) are not implemented.
