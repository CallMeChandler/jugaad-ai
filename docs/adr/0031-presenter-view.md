# ADR 0031 — Presenter view

Accepted on 2026-12-09.

## Design

Presenter view is a separate read-only answer window for practice and authorized live desktop sessions. It mirrors the selected question and current answer from the main session. Use the main window to switch questions, request an answer, start or pause capture, or end the session. Live use requires the existing permission and consent flow.

Rust owns one regular decorated window with a fixed label. Only the main webview can open, update or close it. The companion reads the latest versioned frame and receives coalesced revision notices. The frame contains only the displayed question, answer and model status. Rust bounds the frame and holds it in memory for the window lifetime. The companion opens no API or realtime session: it is a separate page (`presenter.html`) whose bundle excludes the API and realtime client, and its capability grants only the two presenter read commands, so capture and credential commands are denied by Tauri. The app-wide CSP is shared, so this is a code-loading guarantee, not a network sandbox.

## Share a presentation on KDE Plasma Wayland

1. Open **Presenter view** in Jugaad and keep both Jugaad windows on your physical screen.
2. In the meeting app, start sharing a screen. If KDE’s picker offers **Share virtual screen**, select it and choose the resolution.
3. Use **Move to Screen** from the presentation app’s window menu to move it onto the virtual screen. The virtual output exists for the duration of the meeting app’s share.
4. Check the meeting app’s presentation preview or the participant view with synthetic content. Confirm the presentation is visible and Jugaad windows are outside the selected output. See [KDE’s screen casting and recording notes](https://kde.org/announcements/plasma/6/6.8.0/#screen-casting-and-recording).

The meeting app controls which sources it offers. If it offers physical displays only, share a presentation monitor and leave Jugaad on a different monitor. If the meeting allows window sharing, choose the presentation window. A share of the physical display that contains Presenter view can show its contents.

The KDE virtual output has no local viewer of its own. Use the meeting preview where available. For a demo that requires frequent interaction with multiple applications, a separate physical presentation monitor is easier to operate. [KDE virtual screen viewer issue](https://bugs.kde.org/show_bug.cgi?id=517296)
