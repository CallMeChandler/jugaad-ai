# ADR 0031 — Presenter view

Accepted on 2026-12-09.

## Design

Presenter view is a separate read-only answer window for practice and authorized live desktop sessions. It mirrors the selected question and current answer from the main session. Use the main window to switch questions, request an answer, start or pause capture, or end the session. Live use requires the existing permission and consent flow.

Rust owns one regular decorated window with a fixed label. Only the main webview can open, update or close it. The companion reads the latest versioned frame and receives coalesced revision notices. The frame contains only the displayed question, answer and model status. Rust bounds the frame and holds it in memory for the window lifetime. The companion opens no API or realtime session: it is a separate page (`presenter.html`) whose bundle excludes the API and realtime client, and its capability grants only the two presenter read commands, so capture and credential commands are denied by Tauri. The app-wide CSP is shared, so this is a code-loading guarantee, not a network sandbox.

## Same-display privacy policy

Approved on 2026-12-09. Presenter supports ordinary source selection and a separate, opt-in flow for a physical-display share.

- The organiser must explicitly approve AI assistance and agree that the dedicated answer window may be omitted from the user-started share of the presenter’s physical display. Approval applies to that session and can be withdrawn.
- Only the dedicated answer window is eligible. Keep Jugaad visible locally and in ordinary desktop listings. Keep recording and transcription controls and indicators visible, and obtain applicable participant consent for capture.
- This exception is unavailable for proctoring or monitoring bypass, restricted assessments, and sessions that require a complete view of the physical display.
- Publish support for each verified combination of presenter OS, compositor and capture method. Show limited, unsupported and error states when appropriate. Keep manual redaction and standard source selection available for unsupported configurations.

The presenter’s capture path determines which pixels enter the video feed. Recipients on different devices can view the same resulting feed. The broad goal is support across presenter devices wherever the platform permits it.

| Platform | Documented scope |
| --- | --- |
| Windows | Windows 10 version 2004 and later can omit an eligible window from compatible OS capture paths. Older versions may blank its contents. Microsoft limits this to specific capture paths. [Microsoft documentation](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwindowdisplayaffinity) |
| macOS | AppKit’s legacy window-sharing option does not provide reliable exclusion from modern capture. ScreenCaptureKit lets the capturing app choose its sources. [AppKit](https://developer.apple.com/documentation/appkit/nswindow/sharingtype-swift.enum/none) · [ScreenCaptureKit](https://developer.apple.com/documentation/screencapturekit/capturing-screen-content-in-macos) |
| Linux | Some compositor capture paths offer window exclusion, including KDE Plasma. The standard Wayland ScreenCast portal has no portable window-owner exclusion API, and X11 has no equivalent portable window setting. [KDE Plasma](https://kde.org/announcements/plasma/6/6.6.0/#screenshots-and-screen-recording) · [ScreenCast portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.ScreenCast.html) · [X.Org](https://www.x.org/Development/Documentation/Security/) |
| Mobile and browser | Presenter currently runs in the desktop app. Any additional sender platform needs its own validation. |

## Verify a physical-display share

1. Record the organiser’s permission for omitting the dedicated Presenter window when setting up an authorized live session. Use mock data for a first check.
2. Start the session, then open **Presenter view** and choose **Check same-display visibility**. The main session redacts answer content and Presenter opens with a synthetic test card.
3. Start sharing your physical display in the meeting app. On Windows, Jugaad requests native exclusion for the Presenter window. On KDE Plasma Wayland, right-click the separate Presenter window’s system title bar and choose **More Actions → Hide from Screenshots and Screen Recordings** if offered. Plasma 6.6 calls the setting **Hide from Screencast**. [KWin window menu](https://github.com/KDE/kwin/blob/v6.8.3/src/useractions.cpp#L200-L265)
4. Compare the two views. The **Presenter visibility test** card should be on your desktop, and the other participant should see the intended desktop content without the card. If the audience sees the card or you are unsure, choose **Test is visible or I’m unsure**. Keep answers redacted. The card remains available so you can check again.
5. Use **Confirm preview and show answers** only after the audience check passes with the organiser’s approval still in effect. If an active Presenter window becomes visible, use **Redact and recheck** or close it. Redact before changing the share source, capture method or compositor setting, and verify again before releasing answers. Close private Presenter if approval is withdrawn.

The confirmation records what the user observed. Jugaad cannot observe the audience feed or detect every change in an external capture app. The verification step applies to the share being tested. If the KDE option is missing or the card remains visible with it checked, keep answers redacted for that share. On unsupported hosts, use ordinary source selection or **Redact answers in main window**, which also closes an open ordinary companion. Restoring answers is a separate action.

## Share a presentation on KDE Plasma Wayland

1. Open **Presenter view** in Jugaad and keep both Jugaad windows on your physical screen.
2. In the meeting app, start sharing a screen. If KDE’s picker offers **Share virtual screen**, select it and choose the resolution.
3. Use **Move to Screen** from the presentation app’s window menu to move it onto the virtual screen. The virtual output exists for the duration of the meeting app’s share.
4. Check the meeting app’s presentation preview or the participant view with synthetic content. Confirm the presentation is visible and Jugaad windows are outside the selected output. See [KDE’s screen casting and recording notes](https://kde.org/announcements/plasma/6/6.8.0/#screen-casting-and-recording).

The meeting app controls which sources it offers. If it offers physical displays only, share a presentation monitor and leave Jugaad on a different monitor. If the meeting allows window sharing, choose the presentation window. A share of the physical display that contains Presenter view can show its contents.

The KDE virtual output has no local viewer of its own. Use the meeting preview where available. For a demo that requires frequent interaction with multiple applications, a separate physical presentation monitor is easier to operate. [KDE virtual screen viewer issue](https://bugs.kde.org/show_bug.cgi?id=517296)
