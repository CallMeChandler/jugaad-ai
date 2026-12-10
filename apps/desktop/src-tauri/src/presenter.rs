//! An ordinary companion window for explicitly started, authorized presentations.
//! Only the current presentation frame lives here, in process memory.
//! Screenshot requests route to the main window's existing picker and preview.

use std::sync::{Mutex, MutexGuard};

use serde::{Deserialize, Serialize};
use tauri::ipc::Channel;
use tauri::{AppHandle, Emitter, EventTarget, Manager, State, WebviewUrl, WebviewWindow};

use crate::error::{NativeError, NativeResult};

mod privacy;
use privacy::PresenterPrivacyCapability;

pub(crate) const OWNER: &str = "main";
const PRESENTER: &str = "presenter";
const PRESENTER_TITLE: &str = "Jugaad AI Presenter";
const PRIVATE_PRESENTER_TITLE: &str = "Jugaad AI Private Presenter";
const CLOSED_EVENT: &str = "presenter://closed";
const SCREENSHOT_REQUESTED_EVENT: &str = "presenter://screenshot-requested";
const PRIVACY_PREVIEW: &str = "Presenter visibility test";
const MAX_QUESTION_BYTES: usize = 4 * 1024;
const MAX_MARKDOWN_BYTES: usize = 256 * 1024;
const MAX_MODEL_LABEL_BYTES: usize = 256;
const MAX_ERROR_BYTES: usize = 1024;
const MAX_TRANSCRIPT_LINES: usize = 8;
const MAX_TRANSCRIPT_LINE_BYTES: usize = 1024;
const MAX_SESSION_ID_BYTES: usize = 128;
const MAX_REVISION: u64 = (1 << 53) - 1;

#[derive(Clone, Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct PresenterFrame {
    question: Option<String>,
    /// How the displayed question was found (automatic detection or typed).
    #[serde(default)]
    question_info: Option<QuestionInfo>,
    answer: Option<PresenterAnswer>,
    /// Capture state mirrored from the session; capture itself stays in the main window.
    #[serde(default)]
    listening: Option<Listening>,
    /// The most recent transcript lines, oldest first.
    #[serde(default)]
    transcript: Vec<TranscriptLine>,
    /// Whether the owner's current session can open screenshot controls.
    #[serde(default)]
    screenshot_allowed: bool,
}

impl PresenterFrame {
    fn privacy_preview() -> Self {
        Self {
            question: Some(PRIVACY_PREVIEW.into()),
            ..Self::default()
        }
    }
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct QuestionInfo {
    origin: QuestionOrigin,
    kind: QuestionKind,
    is_follow_up: bool,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum QuestionOrigin {
    Detected,
    Manual,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum QuestionKind {
    Behavioral,
    Technical,
    Coding,
    SystemDesign,
    Personal,
    Other,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum AudioSource {
    Mic,
    System,
    Simulated,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum SpeakerLabel {
    Interviewer,
    Candidate,
    Unknown,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Listening {
    capture_active: bool,
    sources: Vec<AudioSource>,
    auto_suggest: bool,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct TranscriptLine {
    source: AudioSource,
    speaker: SpeakerLabel,
    text: String,
    partial: bool,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct PresenterAnswer {
    markdown: String,
    status: AnswerStatus,
    model_label: String,
    is_mock: bool,
    /// Short failure reason when `status` is `failed`.
    #[serde(default)]
    error: Option<String>,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum AnswerStatus {
    Streaming,
    Completed,
    Cancelled,
    Failed,
}

#[derive(Clone, Serialize)]
pub(crate) struct PresenterSnapshot {
    revision: u64,
    frame: PresenterFrame,
    privacy_preview: bool,
}

#[derive(Clone, Serialize)]
struct PresenterSessionEvent {
    session_id: String,
}

#[derive(Clone, Copy, Serialize)]
pub(crate) struct PresenterNotice {
    revision: u64,
}

struct FrameUpdate {
    notice: PresenterNotice,
    channel: Option<Channel<PresenterNotice>>,
}

struct Subscriber {
    channel: Channel<PresenterNotice>,
    pending: bool,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum PresenterMode {
    Ordinary,
    PrivacyPreview,
    PrivacyVerified,
}

enum InitialPresentation {
    Ordinary(PresenterFrame),
    Private,
}

struct Presentation {
    session_id: String,
    mode: PresenterMode,
    snapshot: PresenterSnapshot,
    subscriber: Option<Subscriber>,
}

impl Presentation {
    fn replace_frame(&mut self, revision: u64, frame: PresenterFrame) -> FrameUpdate {
        self.snapshot = PresenterSnapshot {
            revision,
            frame,
            privacy_preview: self.mode == PresenterMode::PrivacyPreview,
        };
        FrameUpdate {
            notice: PresenterNotice { revision },
            channel: self.notification(),
        }
    }

    fn notification(&mut self) -> Option<Channel<PresenterNotice>> {
        let subscriber = self.subscriber.as_mut()?;
        if subscriber.pending {
            return None;
        }
        subscriber.pending = true;
        Some(subscriber.channel.clone())
    }
}

#[derive(Default)]
enum PresenterWindow {
    #[default]
    Closed,
    Opening(Presentation),
    Open(Presentation),
    Closing {
        session_id: String,
    },
}

#[derive(Default)]
struct PresenterData {
    owner_destroyed: bool,
    revision: u64,
    window: PresenterWindow,
}

impl PresenterData {
    fn active(&mut self) -> Option<&mut Presentation> {
        match &mut self.window {
            PresenterWindow::Opening(p) | PresenterWindow::Open(p) => Some(p),
            PresenterWindow::Closed | PresenterWindow::Closing { .. } => None,
        }
    }

    fn next_revision(&mut self) -> NativeResult<u64> {
        if self.revision == MAX_REVISION {
            return Err(NativeError::Internal(
                "Presenter revision counter exhausted".into(),
            ));
        }
        self.revision += 1;
        Ok(self.revision)
    }

    fn reserve(&mut self, session_id: String, initial: InitialPresentation) -> NativeResult<()> {
        if self.owner_destroyed {
            return Err(NativeError::Cancelled("The main window closed".into()));
        }
        if !matches!(self.window, PresenterWindow::Closed) {
            return Err(NativeError::PresenterBusy);
        }
        let (mode, frame) = match initial {
            InitialPresentation::Ordinary(frame) => (PresenterMode::Ordinary, frame),
            InitialPresentation::Private => (
                PresenterMode::PrivacyPreview,
                PresenterFrame::privacy_preview(),
            ),
        };
        self.window = PresenterWindow::Opening(Presentation {
            session_id,
            mode,
            snapshot: PresenterSnapshot {
                revision: self.next_revision()?,
                frame,
                privacy_preview: mode == PresenterMode::PrivacyPreview,
            },
            subscriber: None,
        });
        Ok(())
    }

    fn opened(&mut self) -> bool {
        match std::mem::take(&mut self.window) {
            PresenterWindow::Opening(presentation) => {
                self.window = PresenterWindow::Open(presentation);
                true
            }
            previous => {
                self.window = previous;
                false
            }
        }
    }

    fn update(
        &mut self,
        session_id: &str,
        frame: PresenterFrame,
    ) -> NativeResult<Option<FrameUpdate>> {
        match &self.window {
            PresenterWindow::Open(p) if p.session_id == session_id => {
                if p.mode == PresenterMode::PrivacyPreview {
                    return Err(NativeError::PermissionDenied(
                        "Verify the meeting's share preview before showing real content.".into(),
                    ));
                }
            }
            _ => return Ok(None),
        }

        let revision = self.next_revision()?;
        Ok(self
            .active()
            .map(|presentation| presentation.replace_frame(revision, frame)))
    }

    fn refresh_ordinary(
        &mut self,
        session_id: &str,
        frame: PresenterFrame,
    ) -> NativeResult<FrameUpdate> {
        if !matches!(&self.window, PresenterWindow::Open(p) if p.mode == PresenterMode::Ordinary) {
            return Err(NativeError::PresenterBusy);
        }
        self.update(session_id, frame)?
            .ok_or(NativeError::PresenterBusy)
    }

    fn privacy_preview_revision(
        &self,
        session_id: &str,
        expected: Option<u64>,
    ) -> NativeResult<u64> {
        if let PresenterWindow::Open(p) = &self.window {
            if p.session_id == session_id
                && p.mode == PresenterMode::PrivacyPreview
                && expected.is_none_or(|revision| revision == p.snapshot.revision)
            {
                return Ok(p.snapshot.revision);
            }
        }
        Err(NativeError::PermissionDenied(
            "The Presenter privacy preview is no longer current. Check it again.".into(),
        ))
    }

    fn verify_privacy(
        &mut self,
        session_id: &str,
        preview_revision: u64,
    ) -> NativeResult<FrameUpdate> {
        self.privacy_preview_revision(session_id, Some(preview_revision))?;
        let revision = self.next_revision()?;
        self.active()
            .map(|p| {
                p.mode = PresenterMode::PrivacyVerified;
                p.replace_frame(revision, PresenterFrame::default())
            })
            .ok_or(NativeError::PresenterBusy)
    }

    fn redact(&mut self, session_id: &str) -> NativeResult<FrameUpdate> {
        let PresenterWindow::Open(p) = &self.window else {
            return Err(NativeError::PresenterBusy);
        };
        if p.session_id != session_id || p.mode == PresenterMode::Ordinary {
            return Err(NativeError::PermissionDenied(
                "No private Presenter window is open for this session.".into(),
            ));
        }
        let revision = self.next_revision()?;
        self.active()
            .map(|p| {
                p.mode = PresenterMode::PrivacyPreview;
                if let Some(subscriber) = &mut p.subscriber {
                    subscriber.pending = false;
                }
                p.replace_frame(revision, PresenterFrame::privacy_preview())
            })
            .ok_or(NativeError::PresenterBusy)
    }

    fn pull_snapshot(&mut self) -> Option<PresenterSnapshot> {
        let presentation = self.active()?;
        // Coalesce updates until the renderer fetches the latest frame.
        if let Some(subscriber) = &mut presentation.subscriber {
            subscriber.pending = false;
        }
        Some(presentation.snapshot.clone())
    }

    fn screenshot_request(&self) -> NativeResult<PresenterSessionEvent> {
        let PresenterWindow::Open(presentation) = &self.window else {
            return Err(NativeError::Cancelled(
                "The Presenter window is closed.".into(),
            ));
        };
        if presentation.mode == PresenterMode::PrivacyPreview {
            return Err(NativeError::PermissionDenied(
                "Finish the Presenter visibility check before opening screenshot controls.".into(),
            ));
        }
        if !presentation.snapshot.frame.screenshot_allowed {
            return Err(NativeError::PermissionDenied(
                "Screenshot controls are unavailable for this session.".into(),
            ));
        }
        Ok(PresenterSessionEvent {
            session_id: presentation.session_id.clone(),
        })
    }

    /// Drop the frame immediately while the OS finishes closing the actual window.
    fn begin_close(&mut self, session_id: Option<&str>) -> Option<Subscriber> {
        let presentation = self.active()?;
        if session_id.is_some_and(|id| id != presentation.session_id) {
            return None;
        }
        let session_id = presentation.session_id.clone();
        self.take_presentation(PresenterWindow::Closing { session_id })
            .and_then(|p| p.subscriber)
    }

    fn is_closing(&self, session_id: Option<&str>) -> bool {
        matches!(&self.window, PresenterWindow::Closing { session_id: closing_id }
            if session_id.is_none_or(|id| id == closing_id))
    }

    fn take_presentation(&mut self, next: PresenterWindow) -> Option<Presentation> {
        match std::mem::replace(&mut self.window, next) {
            PresenterWindow::Opening(p) | PresenterWindow::Open(p) => Some(p),
            PresenterWindow::Closing { .. } | PresenterWindow::Closed => None,
        }
    }
}

#[derive(Default)]
pub(crate) struct PresenterState {
    // Serialize renderer commands while native window creation runs on the UI thread.
    // Window callbacks access only the short-lived data lock.
    commands: tokio::sync::Mutex<()>,
    data: Mutex<PresenterData>,
}

impl PresenterState {
    fn data(&self) -> MutexGuard<'_, PresenterData> {
        self.data
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
}

fn require_caller(caller: &str, expected: &str) -> NativeResult<()> {
    if caller == expected {
        Ok(())
    } else {
        Err(NativeError::PermissionDenied(
            "This window cannot use that presenter command".into(),
        ))
    }
}

fn validate_session_id(session_id: &str) -> NativeResult<()> {
    if session_id.is_empty()
        || session_id.len() > MAX_SESSION_ID_BYTES
        || !session_id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
    {
        return Err(NativeError::InvalidArgument(
            "Invalid presenter session ID".into(),
        ));
    }
    Ok(())
}

fn validate_frame(frame: &PresenterFrame) -> NativeResult<()> {
    if frame
        .question
        .as_ref()
        .is_some_and(|question| question.len() > MAX_QUESTION_BYTES)
        || frame.answer.as_ref().is_some_and(|answer| {
            answer.markdown.len() > MAX_MARKDOWN_BYTES
                || answer.model_label.len() > MAX_MODEL_LABEL_BYTES
                || answer
                    .error
                    .as_ref()
                    .is_some_and(|e| e.len() > MAX_ERROR_BYTES)
        })
        || frame
            .listening
            .as_ref()
            .is_some_and(|listening| listening.sources.len() > 3)
        || frame.transcript.len() > MAX_TRANSCRIPT_LINES
        || frame
            .transcript
            .iter()
            .any(|line| line.text.len() > MAX_TRANSCRIPT_LINE_BYTES)
    {
        return Err(NativeError::InvalidArgument(
            "Presentation content is too large".into(),
        ));
    }
    Ok(())
}

fn send_notice(
    notice: PresenterNotice,
    channel: Option<Channel<PresenterNotice>>,
) -> NativeResult<()> {
    if let Some(channel) = channel {
        channel
            .send(notice)
            .map_err(|_| NativeError::Internal("Could not update the presenter window".into()))?;
    }
    Ok(())
}

fn close_window(window: &WebviewWindow) -> NativeResult<()> {
    window
        .destroy()
        .map_err(|_| NativeError::Internal("Could not close the presenter window".into()))
}

#[tauri::command]
pub(crate) async fn presenter_open(
    app: AppHandle,
    caller: WebviewWindow,
    state: State<'_, PresenterState>,
    session_id: String,
    frame: PresenterFrame,
) -> NativeResult<()> {
    require_caller(caller.label(), OWNER)?;
    validate_session_id(&session_id)?;
    validate_frame(&frame)?;
    let _command = state.commands.lock().await;

    if let Some(window) = app.get_webview_window(PRESENTER) {
        let update = state.data().refresh_ordinary(&session_id, frame)?;
        send_notice(update.notice, update.channel)?;
        // Focus is a normal activation request. The window manager decides whether to grant it.
        let _ = window.set_focus();
        return Ok(());
    }

    state
        .data()
        .reserve(session_id, InitialPresentation::Ordinary(frame))?;
    create_presenter(&app, &state, None)
}

fn create_presenter(
    app: &AppHandle,
    state: &PresenterState,
    privacy: Option<PresenterPrivacyCapability>,
) -> NativeResult<()> {
    let private = privacy.is_some();
    let title = if private {
        PRIVATE_PRESENTER_TITLE
    } else {
        PRESENTER_TITLE
    };
    let builder = || {
        let window =
            WebviewWindow::builder(app, PRESENTER, WebviewUrl::App("presenter.html".into()))
                .title(title)
                .inner_size(880.0, 620.0)
                .min_inner_size(480.0, 360.0);
        // KDE Wayland users can apply their own stacking rule to the exact private title.
        #[cfg(target_os = "windows")]
        let window = window.always_on_top(private);
        window
    };
    #[cfg(target_os = "linux")]
    let composited = has_composited_screen(app);
    #[cfg(target_os = "windows")]
    let composited = true;
    #[cfg(any(target_os = "linux", target_os = "windows"))]
    let result = if composited {
        builder()
            .transparent(true)
            .initialization_script(
                "document.addEventListener('DOMContentLoaded', () => document.documentElement.classList.add('presenter-composited'), { once: true });",
            )
            .build()
            .or_else(|_| builder().build())
    } else {
        builder().build()
    };
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    let result = builder().build();
    let window = match result {
        Ok(window) => window,
        Err(_) => {
            let presentation = state.data().take_presentation(PresenterWindow::Closed);
            drop(presentation);
            return Err(NativeError::Internal(
                "Could not open the presenter window".into(),
            ));
        }
    };
    #[cfg(target_os = "macos")]
    set_presenter_alpha(&window);

    if let Some(privacy) = privacy {
        if let Err(error) = privacy.prepare(&window) {
            let subscriber = state.data().begin_close(None);
            notify_close(state, subscriber);
            let _ = close_window(&window);
            return Err(error);
        }
    }
    // The owner can be destroyed or reload while the runtime is creating this window.
    if !state.data().opened() {
        close_window(&window)?;
        return Err(NativeError::Cancelled("The presenter was closed".into()));
    }
    Ok(())
}

#[cfg(target_os = "linux")]
fn has_composited_screen(app: &AppHandle) -> bool {
    // GTK selects the actual display backend. An X11 display without a compositor
    // may expose an RGBA visual even though it cannot blend top-level windows.
    let (send, receive) = std::sync::mpsc::channel();
    app.run_on_main_thread(move || {
        let supported = gdk::Screen::default()
            .is_some_and(|screen| screen.is_composited() && screen.rgba_visual().is_some());
        let _ = send.send(supported);
    })
    .is_ok()
        && receive.recv().unwrap_or(false)
}

// AppKit can composite the ordinary WKWebView without enabling private WebKit settings.
#[cfg(target_os = "macos")]
fn set_presenter_alpha(window: &WebviewWindow) {
    use objc2_app_kit::{NSWindow, NSWorkspace};

    let presenter = window.clone();
    let _ = window.run_on_main_thread(move || {
        let workspace = NSWorkspace::sharedWorkspace();
        if workspace.accessibilityDisplayShouldReduceTransparency()
            || workspace.accessibilityDisplayShouldIncreaseContrast()
        {
            return;
        }
        if let Ok(handle) = presenter.ns_window() {
            // SAFETY: Tauri returns this live window's NSWindow on the AppKit thread.
            if let Some(native) = unsafe { handle.cast::<NSWindow>().as_ref() } {
                native.setAlphaValue(0.92);
            }
        }
    });
}

#[tauri::command]
pub(crate) fn presenter_privacy_capability(
    caller: WebviewWindow,
) -> NativeResult<PresenterPrivacyCapability> {
    require_caller(caller.label(), OWNER)?;
    Ok(privacy::capability())
}

#[tauri::command]
pub(crate) async fn presenter_open_private(
    app: AppHandle,
    caller: WebviewWindow,
    state: State<'_, PresenterState>,
    session_id: String,
    organizer_approved: bool,
) -> NativeResult<PresenterPrivacyCapability> {
    require_caller(caller.label(), OWNER)?;
    validate_session_id(&session_id)?;
    let capability = privacy::capability().require_approval(organizer_approved)?;
    let _command = state.commands.lock().await;
    if app.get_webview_window(PRESENTER).is_some() {
        return Err(NativeError::PresenterBusy);
    }
    state
        .data()
        .reserve(session_id, InitialPresentation::Private)?;
    create_presenter(&app, &state, Some(capability))?;
    Ok(capability)
}

#[tauri::command]
pub(crate) async fn presenter_verify_privacy(
    app: AppHandle,
    caller: WebviewWindow,
    state: State<'_, PresenterState>,
    session_id: String,
) -> NativeResult<()> {
    require_caller(caller.label(), OWNER)?;
    validate_session_id(&session_id)?;
    let preview_revision = state.data().privacy_preview_revision(&session_id, None)?;
    let _command = state.commands.lock().await;
    state
        .data()
        .privacy_preview_revision(&session_id, Some(preview_revision))?;
    let window = app
        .get_webview_window(PRESENTER)
        .ok_or_else(|| NativeError::Cancelled("The Presenter window closed.".into()))?;
    // The caller attests that the actual meeting preview excluded the sample frame.
    // Keep data redacted if the Windows setting cannot be reapplied.
    privacy::capability().prepare(&window)?;
    let update = state.data().verify_privacy(&session_id, preview_revision)?;
    send_notice(update.notice, update.channel)
}

#[tauri::command]
pub(crate) async fn presenter_redact(
    caller: WebviewWindow,
    state: State<'_, PresenterState>,
    session_id: String,
) -> NativeResult<()> {
    require_caller(caller.label(), OWNER)?;
    validate_session_id(&session_id)?;
    let _command = state.commands.lock().await;
    let update = state.data().redact(&session_id)?;
    send_notice(update.notice, update.channel)
}

#[tauri::command]
pub(crate) async fn presenter_update(
    app: AppHandle,
    caller: WebviewWindow,
    state: State<'_, PresenterState>,
    session_id: String,
    frame: PresenterFrame,
) -> NativeResult<bool> {
    require_caller(caller.label(), OWNER)?;
    validate_session_id(&session_id)?;
    validate_frame(&frame)?;
    let _command = state.commands.lock().await;
    if app.get_webview_window(PRESENTER).is_none() {
        return Ok(false);
    }

    let update = state.data().update(&session_id, frame)?;
    if let Some(update) = update {
        send_notice(update.notice, update.channel)?;
        return Ok(true);
    }
    Ok(false)
}

#[tauri::command]
pub(crate) async fn presenter_close(
    app: AppHandle,
    caller: WebviewWindow,
    state: State<'_, PresenterState>,
    session_id: String,
) -> NativeResult<()> {
    require_caller(caller.label(), OWNER)?;
    validate_session_id(&session_id)?;
    let _command = state.commands.lock().await;
    let (closing, subscriber) = {
        let mut data = state.data();
        let subscriber = data.begin_close(Some(&session_id));
        (data.is_closing(Some(&session_id)), subscriber)
    };
    notify_close(&state, subscriber);
    if closing {
        if let Some(window) = app.get_webview_window(PRESENTER) {
            close_window(&window)?;
        }
    }
    Ok(())
}

#[tauri::command]
pub(crate) fn presenter_snapshot(
    caller: WebviewWindow,
    state: State<'_, PresenterState>,
) -> NativeResult<Option<PresenterSnapshot>> {
    require_caller(caller.label(), PRESENTER)?;
    Ok(state.data().pull_snapshot())
}

#[tauri::command]
pub(crate) fn presenter_subscribe(
    caller: WebviewWindow,
    state: State<'_, PresenterState>,
    on_frame: Channel<PresenterNotice>,
) -> NativeResult<()> {
    require_caller(caller.label(), PRESENTER)?;
    let subscriber = Subscriber {
        channel: on_frame,
        pending: false,
    };
    let mut data = state.data();
    if let Some(presentation) = data.active() {
        let replaced = presentation.subscriber.replace(subscriber);
        // Dropping a channel can call the runtime.
        drop(data);
        drop(replaced);
    }
    Ok(())
}

#[tauri::command]
pub(crate) async fn presenter_request_screenshot(
    app: AppHandle,
    caller: WebviewWindow,
    state: State<'_, PresenterState>,
) -> NativeResult<()> {
    require_caller(caller.label(), PRESENTER)?;
    let _command = state.commands.lock().await;
    let request = state.data().screenshot_request()?;
    crate::tray::restore_main(&app)
        .map_err(|_| NativeError::Internal("Could not open the main window.".into()))?;
    app.emit_to(
        EventTarget::webview_window(OWNER),
        SCREENSHOT_REQUESTED_EVENT,
        request,
    )
    .map_err(|_| NativeError::Internal("Could not open screenshot controls.".into()))
}

fn notify_close(state: &PresenterState, subscriber: Option<Subscriber>) {
    // Ask the child to clear even if the OS delays destroying the native window.
    if let Some(subscriber) = subscriber {
        let revision = state.data().next_revision();
        if let Ok(revision) = revision {
            let _ = send_notice(PresenterNotice { revision }, Some(subscriber.channel));
        }
    }
}

pub(crate) fn clear_on_owner_load(app: &AppHandle) {
    close_from_owner(app, false);
}

fn close_from_owner(app: &AppHandle, owner_destroyed: bool) {
    let state = app.state::<PresenterState>();
    let (closing, subscriber) = {
        let mut data = state.data();
        data.owner_destroyed |= owner_destroyed;
        let subscriber = data.begin_close(None);
        (data.is_closing(None), subscriber)
    };
    notify_close(&state, subscriber);
    if closing {
        if let Some(window) = app.get_webview_window(PRESENTER) {
            let _ = close_window(&window);
        }
    }
}

pub(crate) fn on_window_destroyed(app: &AppHandle, label: &str) {
    match label {
        OWNER => close_from_owner(app, true),
        PRESENTER => {
            let state = app.state::<PresenterState>();
            let presentation = state.data().take_presentation(PresenterWindow::Closed);
            if let Some(presentation) = presentation {
                let closed = PresenterSessionEvent {
                    session_id: presentation.session_id,
                };
                let _ = app.emit_to(EventTarget::webview_window(OWNER), CLOSED_EVENT, closed);
            }
        }
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use serde_json::{json, Value};

    use super::*;

    fn frame(question: &str) -> PresenterFrame {
        PresenterFrame {
            question: Some(question.into()),
            ..PresenterFrame::default()
        }
    }

    fn ordinary(question: &str) -> InitialPresentation {
        InitialPresentation::Ordinary(frame(question))
    }

    #[test]
    fn lifecycle_rejects_stale_updates_and_clears_before_native_close() {
        let mut data = PresenterData::default();
        assert!(data.pull_snapshot().is_none());
        data.reserve("first".into(), ordinary("First question"))
            .unwrap();
        assert_eq!(data.pull_snapshot().unwrap().revision, 1);
        assert!(data.reserve("other".into(), ordinary("Other")).is_err());
        assert!(data.opened());
        assert!(data.update("other", frame("Stale")).unwrap().is_none());
        data.begin_close(Some("other"));
        assert!(data.pull_snapshot().is_some());

        let update = data
            .update("first", frame("New question"))
            .unwrap()
            .unwrap();
        assert_eq!(update.notice.revision, 2);
        data.begin_close(Some("first"));
        assert!(data.is_closing(Some("first")));
        assert!(!data.is_closing(Some("other")));
        assert!(data.pull_snapshot().is_none());
        assert!(data.update("first", frame("Stale")).unwrap().is_none());
        assert!(data.reserve("next".into(), ordinary("Too early")).is_err());
        assert!(data.take_presentation(PresenterWindow::Closed).is_none());

        data.reserve("next".into(), ordinary("Next question"))
            .unwrap();
        assert_eq!(data.pull_snapshot().unwrap().revision, 3);
    }

    #[test]
    fn owner_close_cancels_pending_window_creation() {
        let mut data = PresenterData::default();
        data.reserve("first".into(), ordinary("First question"))
            .unwrap();
        data.owner_destroyed = true;
        data.begin_close(None);
        assert!(!data.opened());
        assert!(data.pull_snapshot().is_none());
        assert!(data.take_presentation(PresenterWindow::Closed).is_none());
        assert!(data.reserve("next".into(), ordinary("Stale")).is_err());
    }

    #[test]
    fn notifications_coalesce_until_reader_pulls_latest_frame() {
        let mut data = PresenterData::default();
        data.reserve("session".into(), ordinary("Initial")).unwrap();
        assert!(data.opened());
        data.active().unwrap().subscriber = Some(Subscriber {
            channel: Channel::new(|_| Ok(())),
            pending: false,
        });

        let first = data.update("session", frame("One")).unwrap().unwrap();
        assert!(first.channel.is_some());
        let second = data.update("session", frame("Two")).unwrap().unwrap();
        assert!(second.channel.is_none());
        let received = data.pull_snapshot().unwrap();
        assert_eq!(received.revision, second.notice.revision);
        assert_eq!(received.frame.question.as_deref(), Some("Two"));
        let third = data.update("session", frame("Three")).unwrap().unwrap();
        assert!(third.channel.is_some());
    }

    #[test]
    fn ipc_payload_has_only_presenter_fields_and_valid_status() {
        let source = json!({
            "question": "A question",
            "question_info": { "origin": "detected", "kind": "system_design", "is_follow_up": true },
            "answer": {
                "markdown": "An answer",
                "status": "completed",
                "model_label": "Example model",
                "is_mock": true,
                "error": null
            },
            "listening": { "capture_active": true, "sources": ["system", "mic"], "auto_suggest": true },
            "transcript": [
                { "source": "system", "speaker": "unknown", "text": "Tell me about", "partial": true }
            ],
            "screenshot_allowed": false
        });
        let frame: PresenterFrame = serde_json::from_value(source.clone()).unwrap();
        let wire = serde_json::to_value(PresenterSnapshot {
            revision: 7,
            frame,
            privacy_preview: false,
        })
        .unwrap();
        assert_eq!(
            wire,
            json!({ "revision": 7, "frame": source, "privacy_preview": false })
        );
        // Older frames without the optional fields still parse.
        let legacy: PresenterFrame = serde_json::from_value(json!({
            "question": null, "answer": null
        }))
        .unwrap();
        assert!(!legacy.screenshot_allowed);
        assert!(serde_json::from_value::<PresenterFrame>(json!({
            "question": null, "answer": null, "notes": "Not part of a presentation"
        }))
        .is_err());
        assert!(serde_json::from_value::<PresenterFrame>(json!({
            "question": null, "answer": null,
            "transcript": [{ "source": "screen", "speaker": "unknown", "text": "x", "partial": false }]
        }))
        .is_err());
        assert!(serde_json::from_value::<PresenterFrame>(json!({
            "question": null, "answer": null,
            "transcript": [{ "source": "mic", "speaker": "candidate", "text": "x", "partial": false, "segment_id": "1" }]
        }))
        .is_err());
        assert!(serde_json::from_value::<PresenterFrame>(json!({
            "question": "Q", "answer": null,
            "question_info": { "origin": "guessed", "kind": "other", "is_follow_up": false }
        }))
        .is_err());
        assert!(serde_json::from_value::<PresenterFrame>(json!({
            "question": null, "answer": null, "privacy_preview": true
        }))
        .is_err());
        assert!(serde_json::from_value::<AnswerStatus>(json!("draft")).is_err());
    }

    #[test]
    fn private_frames_require_matching_verification_and_ordinary_open_cannot_bypass_it() {
        let mut data = PresenterData::default();
        data.reserve("private".into(), InitialPresentation::Private)
            .unwrap();
        assert!(data.privacy_preview_revision("private", None).is_err());
        assert!(data.opened());
        assert!(data.privacy_preview_revision("wrong", None).is_err());
        assert!(data.update("private", frame("Real question")).is_err());
        assert!(data
            .refresh_ordinary("private", frame("Real question"))
            .is_err());
        let preview = data.pull_snapshot().unwrap();
        assert_eq!(preview.frame.question.as_deref(), Some(PRIVACY_PREVIEW));
        assert!(preview.frame.answer.is_none());
        assert_eq!(
            serde_json::to_value(&preview).unwrap()["privacy_preview"],
            json!(true)
        );

        data.verify_privacy("private", preview.revision).unwrap();
        let verified = data.pull_snapshot().unwrap();
        assert!(verified.revision > preview.revision);
        assert!(verified.frame.question.is_none());
        assert!(!verified.privacy_preview);
        assert!(data
            .refresh_ordinary("private", frame("Other question"))
            .is_err());
        assert!(data
            .update("private", frame("Real question"))
            .unwrap()
            .is_some());
        let real = data.pull_snapshot().unwrap();
        assert!(real.revision > preview.revision);
        assert_eq!(real.frame.question.as_deref(), Some("Real question"));
        assert!(!real.privacy_preview);
    }

    #[test]
    fn redaction_discards_private_content_and_requires_rechecking() {
        let mut data = PresenterData::default();
        data.reserve("private".into(), InitialPresentation::Private)
            .unwrap();
        assert!(data.opened());
        let preview = data.pull_snapshot().unwrap();
        data.verify_privacy("private", preview.revision).unwrap();
        data.active().unwrap().subscriber = Some(Subscriber {
            channel: Channel::new(|_| Ok(())),
            pending: false,
        });
        let published = data
            .update("private", frame("Real question"))
            .unwrap()
            .unwrap();
        assert!(data.redact("wrong").is_err());
        let redacted = data.redact("private").unwrap();
        assert!(redacted.notice.revision > published.notice.revision);
        assert!(redacted.channel.is_some());
        let redacted_snapshot = data.pull_snapshot().unwrap();
        assert_eq!(
            redacted_snapshot.frame.question.as_deref(),
            Some(PRIVACY_PREVIEW)
        );
        assert!(redacted_snapshot.privacy_preview);
        assert!(data.update("private", frame("Real question")).is_err());
        assert!(data.verify_privacy("private", preview.revision).is_err());
        data.verify_privacy("private", redacted.notice.revision)
            .unwrap();

        data.begin_close(Some("private"));
        assert!(data.pull_snapshot().is_none());
        assert!(data.privacy_preview_revision("private", None).is_err());
        assert!(data.take_presentation(PresenterWindow::Closed).is_none());
        data.reserve("private".into(), InitialPresentation::Private)
            .unwrap();
        assert!(data.opened());
        assert!(data.update("private", frame("Real question")).is_err());
    }

    #[test]
    fn ordinary_presenter_rejects_private_only_commands() {
        let mut data = PresenterData::default();
        data.reserve("ordinary".into(), ordinary("Question"))
            .unwrap();
        assert!(data.opened());
        assert!(!data.pull_snapshot().unwrap().privacy_preview);
        assert!(data.privacy_preview_revision("ordinary", None).is_err());
        assert!(data.redact("ordinary").is_err());
        assert!(data
            .update("ordinary", frame(PRIVACY_PREVIEW))
            .unwrap()
            .is_some());
        assert!(!data.pull_snapshot().unwrap().privacy_preview);
    }

    #[test]
    fn screenshot_requests_use_the_open_presenters_session_and_reject_preview() {
        let mut data = PresenterData::default();
        let allowed_frame = || PresenterFrame {
            screenshot_allowed: true,
            ..frame("Test question")
        };
        assert!(data.screenshot_request().is_err());
        data.reserve(
            "ordinary".into(),
            InitialPresentation::Ordinary(allowed_frame()),
        )
        .unwrap();
        assert!(data.screenshot_request().is_err());
        assert!(data.opened());
        assert_eq!(data.screenshot_request().unwrap().session_id, "ordinary");
        assert!(data
            .update("ordinary", frame("Consent unavailable"))
            .unwrap()
            .is_some());
        assert!(data.screenshot_request().is_err());
        assert!(data.take_presentation(PresenterWindow::Closed).is_some());

        data.reserve("private".into(), InitialPresentation::Private)
            .unwrap();
        assert!(data.opened());
        assert!(data.screenshot_request().is_err());
        let revision = data.privacy_preview_revision("private", None).unwrap();
        data.verify_privacy("private", revision).unwrap();
        assert!(data.screenshot_request().is_err());
        assert!(data.update("private", allowed_frame()).unwrap().is_some());
        let request = serde_json::to_value(data.screenshot_request().unwrap()).unwrap();
        assert_eq!(request, json!({ "session_id": "private" }));
        data.redact("private").unwrap();
        assert!(data.screenshot_request().is_err());
        data.begin_close(Some("private"));
        assert!(data.screenshot_request().is_err());
    }

    #[test]
    fn validation_bounds_payload_and_session_id() {
        assert!(validate_session_id("01995230-aaaa-4666-9b30-0123456789ab").is_ok());
        assert!(validate_session_id("").is_err());
        assert!(validate_session_id("invalid session ID").is_err());
        assert!(validate_session_id(&"a".repeat(MAX_SESSION_ID_BYTES + 1)).is_err());
        assert!(validate_frame(&frame(&"é".repeat(MAX_QUESTION_BYTES / 2))).is_ok());
        assert!(validate_frame(&frame(&"é".repeat(MAX_QUESTION_BYTES / 2 + 1))).is_err());
        let mut large = PresenterFrame {
            answer: Some(PresenterAnswer {
                markdown: "a".repeat(MAX_MARKDOWN_BYTES + 1),
                status: AnswerStatus::Streaming,
                model_label: "Example".into(),
                is_mock: false,
                error: None,
            }),
            ..PresenterFrame::default()
        };
        assert!(validate_frame(&large).is_err());
        let answer = large.answer.as_mut().unwrap();
        answer.markdown.clear();
        answer.model_label = "a".repeat(MAX_MODEL_LABEL_BYTES + 1);
        assert!(validate_frame(&large).is_err());
        let answer = large.answer.as_mut().unwrap();
        answer.model_label = "Example".into();
        answer.error = Some("e".repeat(MAX_ERROR_BYTES + 1));
        assert!(validate_frame(&large).is_err());
        large.answer.as_mut().unwrap().error = Some("Provider timed out".into());
        assert!(validate_frame(&large).is_ok());

        let line = |text: String| TranscriptLine {
            source: AudioSource::System,
            speaker: SpeakerLabel::Unknown,
            text,
            partial: false,
        };
        let mut transcript = PresenterFrame {
            transcript: (0..MAX_TRANSCRIPT_LINES)
                .map(|_| line("é".repeat(MAX_TRANSCRIPT_LINE_BYTES / 2)))
                .collect(),
            ..PresenterFrame::default()
        };
        assert!(validate_frame(&transcript).is_ok());
        transcript.transcript.push(line("one too many".into()));
        assert!(validate_frame(&transcript).is_err());
        transcript.transcript.truncate(1);
        transcript.transcript[0].text = "a".repeat(MAX_TRANSCRIPT_LINE_BYTES + 1);
        assert!(validate_frame(&transcript).is_err());
        transcript.transcript.clear();
        transcript.listening = Some(Listening {
            capture_active: true,
            sources: vec![AudioSource::Mic; 4],
            auto_suggest: true,
        });
        assert!(validate_frame(&transcript).is_err());
    }

    #[test]
    fn capability_files_and_runtime_caller_checks_agree() {
        let owner: Value =
            serde_json::from_str(include_str!("../capabilities/default.json")).unwrap();
        let child: Value =
            serde_json::from_str(include_str!("../capabilities/presenter.json")).unwrap();
        assert_eq!(owner["windows"], json!([OWNER]));
        assert_eq!(child["windows"], json!([PRESENTER]));
        let owner_permissions = owner["permissions"].as_array().unwrap();
        let child_permissions = child["permissions"].as_array().unwrap();
        for command in [
            "open",
            "update",
            "close",
            "privacy-capability",
            "open-private",
            "verify-privacy",
            "redact",
        ] {
            let permission = json!(format!("allow-presenter-{command}"));
            assert!(owner_permissions.contains(&permission));
            assert!(!child_permissions.contains(&permission));
        }
        assert_eq!(
            child_permissions,
            &[
                json!("allow-presenter-snapshot"),
                json!("allow-presenter-subscribe"),
                json!("allow-presenter-request-screenshot"),
            ]
        );
        assert!(child_permissions
            .iter()
            .all(|p| !owner_permissions.contains(p)));
        assert!(require_caller(OWNER, OWNER).is_ok());
        assert!(require_caller(PRESENTER, PRESENTER).is_ok());
        assert!(require_caller(OWNER, PRESENTER).is_err());
        assert!(require_caller(PRESENTER, OWNER).is_err());
    }
}
