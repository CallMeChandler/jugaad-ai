//! An ordinary companion window for explicitly started, authorized presentations.
//! Only the current presentation frame lives here, in process memory.

use std::sync::{Mutex, MutexGuard};

use serde::{Deserialize, Serialize};
use tauri::ipc::Channel;
use tauri::{AppHandle, Emitter, EventTarget, Manager, State, WebviewUrl, WebviewWindow};

use crate::error::{NativeError, NativeResult};

pub(crate) const OWNER: &str = "main";
const PRESENTER: &str = "presenter";
const CLOSED_EVENT: &str = "presenter://closed";
const MAX_QUESTION_BYTES: usize = 4 * 1024;
const MAX_MARKDOWN_BYTES: usize = 256 * 1024;
const MAX_MODEL_LABEL_BYTES: usize = 256;
const MAX_ERROR_BYTES: usize = 1024;
const MAX_SESSION_ID_BYTES: usize = 128;
const MAX_REVISION: u64 = (1 << 53) - 1;

#[derive(Clone, Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct PresenterFrame {
    question: Option<String>,
    answer: Option<PresenterAnswer>,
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
}

#[derive(Clone, Serialize)]
struct PresenterClosed {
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

struct Presentation {
    session_id: String,
    snapshot: PresenterSnapshot,
    subscriber: Option<Subscriber>,
}

impl Presentation {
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

    fn reserve(&mut self, session_id: String, frame: PresenterFrame) -> NativeResult<()> {
        if self.owner_destroyed {
            return Err(NativeError::Cancelled("The main window closed".into()));
        }
        if !matches!(self.window, PresenterWindow::Closed) {
            return Err(NativeError::PresenterBusy);
        }
        self.window = PresenterWindow::Opening(Presentation {
            session_id,
            snapshot: PresenterSnapshot {
                revision: self.next_revision()?,
                frame,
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
        if !matches!(&self.window, PresenterWindow::Open(p) if p.session_id == session_id) {
            return Ok(None);
        }

        let revision = self.next_revision()?;
        Ok(self.active().map(|presentation| {
            presentation.snapshot = PresenterSnapshot { revision, frame };
            FrameUpdate {
                notice: PresenterNotice { revision },
                channel: presentation.notification(),
            }
        }))
    }

    fn pull_snapshot(&mut self) -> Option<PresenterSnapshot> {
        let presentation = self.active()?;
        // Coalesce updates until the renderer fetches the latest frame.
        if let Some(subscriber) = &mut presentation.subscriber {
            subscriber.pending = false;
        }
        Some(presentation.snapshot.clone())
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
        let update = state
            .data()
            .update(&session_id, frame)?
            .ok_or(NativeError::PresenterBusy)?;
        send_notice(update.notice, update.channel)?;
        // Focus is a normal activation request. The window manager decides whether to grant it.
        let _ = window.set_focus();
        return Ok(());
    }

    state.data().reserve(session_id, frame)?;
    let presenter =
        WebviewWindow::builder(&app, PRESENTER, WebviewUrl::App("presenter.html".into()))
            .title("Jugaad AI Presenter")
            .inner_size(880.0, 620.0)
            .min_inner_size(480.0, 360.0)
            .build();
    let window = match presenter {
        Ok(window) => window,
        Err(_) => {
            let presentation = state.data().take_presentation(PresenterWindow::Closed);
            drop(presentation);
            return Err(NativeError::Internal(
                "Could not open the presenter window".into(),
            ));
        }
    };

    // The owner can be destroyed or reload while the runtime is creating this window.
    if !state.data().opened() {
        close_window(&window)?;
        return Err(NativeError::Cancelled("The presenter was closed".into()));
    }
    Ok(())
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
                let closed = PresenterClosed {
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
            answer: None,
        }
    }

    #[test]
    fn lifecycle_rejects_stale_updates_and_clears_before_native_close() {
        let mut data = PresenterData::default();
        assert!(data.pull_snapshot().is_none());
        data.reserve("first".into(), frame("First question"))
            .unwrap();
        assert_eq!(data.pull_snapshot().unwrap().revision, 1);
        assert!(data.reserve("other".into(), frame("Other")).is_err());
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
        assert!(data.reserve("next".into(), frame("Too early")).is_err());
        assert!(data.take_presentation(PresenterWindow::Closed).is_none());

        data.reserve("next".into(), frame("Next question")).unwrap();
        assert_eq!(data.pull_snapshot().unwrap().revision, 3);
    }

    #[test]
    fn owner_close_cancels_pending_window_creation() {
        let mut data = PresenterData::default();
        data.reserve("first".into(), frame("First question"))
            .unwrap();
        data.owner_destroyed = true;
        data.begin_close(None);
        assert!(!data.opened());
        assert!(data.pull_snapshot().is_none());
        assert!(data.take_presentation(PresenterWindow::Closed).is_none());
        assert!(data.reserve("next".into(), frame("Stale")).is_err());
    }

    #[test]
    fn notifications_coalesce_until_reader_pulls_latest_frame() {
        let mut data = PresenterData::default();
        data.reserve("session".into(), frame("Initial")).unwrap();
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
            "answer": {
                "markdown": "An answer",
                "status": "completed",
                "model_label": "Example model",
                "is_mock": true,
                "error": null
            }
        });
        let frame: PresenterFrame = serde_json::from_value(source.clone()).unwrap();
        let wire = serde_json::to_value(PresenterSnapshot { revision: 7, frame }).unwrap();
        assert_eq!(wire, json!({ "revision": 7, "frame": source }));
        assert!(serde_json::from_value::<PresenterFrame>(json!({
            "question": null, "answer": null, "transcript": "Not part of a presentation"
        }))
        .is_err());
        assert!(serde_json::from_value::<AnswerStatus>(json!("draft")).is_err());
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
        for command in ["open", "update", "close"] {
            let permission = json!(format!("allow-presenter-{command}"));
            assert!(owner_permissions.contains(&permission));
            assert!(!child_permissions.contains(&permission));
        }
        assert_eq!(
            child_permissions,
            &[
                json!("allow-presenter-snapshot"),
                json!("allow-presenter-subscribe"),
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
