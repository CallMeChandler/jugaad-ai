# ADR 0031 — Presenter view

Accepted on 2026-12-09.

## Design

Presenter view is a separate answer window for practice and authorized live desktop sessions. It mirrors the selected question and current answer from the main session. Use the main window to switch questions, request an answer, start or pause capture, or end the session. Live use requires the existing permission and consent flow.

Rust owns one regular decorated window with a fixed label. Only the main webview can open, update or close it. The companion reads the latest versioned frame and receives coalesced revision notices. The frame contains the displayed question with how it was found (detected or typed, kind, follow-up), its answer and model status, a mirror of capture state and screenshot availability, and at most eight recent transcript lines of 1 KiB each, echo lines excluded. Rust bounds the frame and holds it in memory for the window lifetime. Presenter is a separate page (`presenter.html`) whose bundle excludes the API and realtime client. Its capability grants the two Presenter read commands and a request to open the session’s screenshot dialog. Consent, capture, previews, uploads and credentials are handled by the main window. [Snapshot handoff](0017-explicit-screen-snapshots.md#presenter-handoff)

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

## Keep private Presenter visible while switching apps

Windows requests always-on-top when opening the dedicated private Presenter. On KDE Plasma Wayland, right-click the **Jugaad AI Private Presenter** title bar and select **Keep Above Others** to pin the current window. For automatic setup on future opens, use **More Actions → Configure Special Window Settings** or the **Window Rules** page in System Settings. [KWin window menu](https://github.com/KDE/kwin/blob/v6.8.3/src/useractions.cpp#L240-L265)

1. Detect the private Presenter window. Match the detected **Window class (application)** and the exact window title **Jugaad AI Private Presenter**. That title applies only to the same-display privacy flow.
2. Add **Keep above other windows** and **Hide from screenshots and screen recordings**. Set each property to **Apply Initially → Yes**, then save. KWin applies both settings when a matching window opens. Existing windows may need to be reopened. Delete the rule in System Settings to remove the saved defaults. [KDE rule matching](https://docs.kde.org/stable_kf6/en/kwin/kcontrol/windowspecific/window-matching0.html) · [KWin rule application](https://github.com/KDE/kwin/blob/v6.8.3/src/xdgshellwindow.cpp#L1188-L1200)
3. Repeat the audience-side visibility check for each physical-display share. A saved KDE rule is a compositor setting and does not verify the meeting app’s output.

Pinning applies to normal windows on the current desktop. An active fullscreen window can cover Presenter, and switching to a different virtual desktop can move it out of view. Use a maximized meeting window for ordinary app and browser-tab switching. [KWin stacking layers](https://github.com/KDE/kwin/blob/v6.8.3/src/window.cpp#L539-L551)

To leave Private Presenter out of KDE’s Alt+Tab list, optionally add **Skip switcher → Apply Initially → Yes** to the same exact-title rule. **Remember** also applies the saved value when the window opens. Keep its Task Manager entry so the window remains accessible from the desktop panel. The main window drops out of Alt+Tab while it is minimized to the tray. [KWin rule properties](https://github.com/KDE/kwin/blob/v6.8.3/src/kcms/rules/rulesmodel.cpp#L520-L534) · [KWin rule settings](https://docs.kde.org/stable_kf6/en/kwin/kcontrol/windowspecific/window-attributes1.html)

Use the entry’s title to troubleshoot. **Jugaad AI** is the main window, which the screenshot button restores. Use **Minimize to tray** when finished with that dialog. **Jugaad AI Presenter** is the ordinary companion. Choose **Check same-display visibility** for **Jugaad AI Private Presenter**. For that exact title, check the class detected by KWin, confirm **Skip switcher** is enabled, and close and reopen the window so the saved rule applies. [How KWin applies window rules](https://docs.kde.org/stable_kf6/en/kwin/kcontrol/windowspecific/window-attributes1.html)

KWin applies the exclusion flag to its own screenshots and compatible display streams. Confirm the share in the meeting app and check any screenshot tool you plan to use. [KWin screenshots](https://github.com/KDE/kwin/blob/v6.8.3/src/plugins/screenshot/screenshot.cpp#L32-L44) · [KWin display capture](https://github.com/KDE/kwin/blob/v6.8.3/src/plugins/screencast/filteredsceneview.cpp#L13-L35)

For continuous suggestions, enable **Automatic suggestions** at session setup and select the consented audio input when starting the session. On Linux, choose the output that plays meeting audio under **Settings → Audio devices** before selecting system audio at session start. The main Jugaad window keeps capture, transcription and session controls. The verified Presenter follows the latest detected question and its streamed answer as focus moves between apps. Pausing, ending or leaving the Jugaad session stops capture as before.

## Minimize the session window to the tray

Opening ordinary Presenter moves the main window to the system tray when a usable tray is available. Private Presenter keeps the main window visible during the audience test and minimizes it after a successful confirmation. The same session and its webview stay open. On subsequent visits to the main window, **Minimize to tray** in the sidebar hides it again.

Choose **Open Jugaad** in the tray or menu bar to restore the session and reach Pause or End. The tray shows whether native audio capture is active. **Quit Jugaad** exits and releases audio devices. Jugaad also watches native minimize state on Windows, macOS and X11. macOS keeps its usual Dock entry. On Linux, Jugaad checks that the tray host registered the app icon and restores the main window if the tray disappears. On Wayland, use the in-app minimize action because native title-bar minimization has no reliable app-readable notification. [Tauri system tray](https://v2.tauri.app/learn/system-tray/) · [Wayland xdg-shell](https://wayland.app/protocols/xdg-shell#xdg_toplevel:request:set_minimized)

## Share a presentation on KDE Plasma Wayland

1. Open **Presenter view** in Jugaad and keep both Jugaad windows on your physical screen.
2. In the meeting app, start sharing a screen. If KDE’s picker offers **Share virtual screen**, select it and choose the resolution.
3. Use **Move to Screen** from the presentation app’s window menu to move it onto the virtual screen. The virtual output exists for the duration of the meeting app’s share.
4. Check the meeting app’s presentation preview or the participant view with synthetic content. Confirm the presentation is visible and Jugaad windows are outside the selected output. See [KDE’s screen casting and recording notes](https://kde.org/announcements/plasma/6/6.8.0/#screen-casting-and-recording).

The meeting app controls which sources it offers. If it offers physical displays only, share a presentation monitor and leave Jugaad on a different monitor. If the meeting allows window sharing, choose the presentation window. A share of the physical display that contains Presenter view can show its contents.

The KDE virtual output has no local viewer of its own. Use the meeting preview where available. For a demo that requires frequent interaction with multiple applications, a separate physical presentation monitor is easier to operate. [KDE virtual screen viewer issue](https://bugs.kde.org/show_bug.cgi?id=517296)

## Presenter background when pinned over a meeting

Ordinary and Private Presenter share the same background treatment. On a composited Linux display and on Windows, Tauri requests a transparent window. The webview paints the gaps between cards at 58% opacity. The layered question and answer panels are approximately 92% and 94% opaque respectively, with text drawn at full opacity. The visibility-test card has a solid surface. Reduced-transparency and forced-colors media settings select solid panels where the webview supports them. [GDK compositor detection](https://docs.gtk.org/gdk3/method.Screen.is_composited.html) · [Tauri window transparency](https://docs.rs/tauri/2.13.0/tauri/webview/struct.WebviewWindowBuilder.html#method.transparent)

On macOS, Presenter requests 92% opacity for the whole window through AppKit. Opening it with Reduce Transparency or Increase Contrast enabled uses full opacity. The browser preview and Linux displays without a compositor use a solid background. Transparency controls how the window looks to the person at the computer. Audience visibility still depends on the selected capture source and the existing per-session confirmation. [AppKit window opacity](https://developer.apple.com/documentation/appkit/nswindow/alphavalue)
