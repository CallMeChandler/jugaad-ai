//! Jugaad desktop native layer.
//!
//! Scope is deliberately narrow: list input devices and output monitors, a
//! visible level test, user-started microphone capture, user-started system-audio
//! capture from an explicitly chosen output (Linux, authorized live sessions
//! only — the server enforces consent), and user-initiated screenshots through
//! the desktop's own dialog. The approved Presenter window owns its separate
//! visibility check. Audio device use is shown in the native tray when the
//! main window is tucked away, and closing the main window or quitting stops capture.

pub mod audio;
pub mod dsp;
pub mod engine;
pub mod error;
pub mod frame;
pub mod platform;
mod presenter;
pub mod screenshot;
pub mod secrets;
mod tray;
pub mod uplink;

use std::sync::Arc;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};
use tokio::sync::Mutex;

use engine::{CaptureStatus, Engine, StatusSink, FRAME_QUEUE};
use error::{NativeError, NativeResult};
use frame::Source;

struct TauriSink {
    app: AppHandle,
    event: &'static str,
    source: Source,
}

impl StatusSink for TauriSink {
    fn emit(&self, status: &CaptureStatus) {
        tray::capture_changed(&self.app, self.source, status);
        if let Err(e) = self.app.emit_to("main", self.event, status) {
            tracing::warn!(error = %e, "failed to emit capture status");
        }
    }
}

type SharedEngine = Arc<Mutex<Engine>>;

/// One engine per source so mic and system audio run (and are shown) independently.
struct Engines {
    mic: SharedEngine,
    system: SharedEngine,
}

impl Engines {
    fn get(&self, source: Source) -> SharedEngine {
        match source {
            Source::Mic => self.mic.clone(),
            Source::System => self.system.clone(),
        }
    }
}

fn parse_source(source: Option<&str>) -> NativeResult<Source> {
    match source.unwrap_or("mic") {
        "mic" => Ok(Source::Mic),
        "system" => Ok(Source::System),
        _ => Err(NativeError::InvalidArgument(
            "source must be mic or system".into(),
        )),
    }
}

#[derive(Serialize)]
struct PlatformInfo {
    os: &'static str,
    arch: &'static str,
    capture_backends: Vec<&'static str>,
    capabilities: platform::Capabilities,
    /// Linux desktop environment ("kde", "gnome", "other"); null elsewhere. Used only
    /// to tailor sharing instructions.
    desktop: Option<&'static str>,
}

#[tauri::command]
fn platform_info() -> PlatformInfo {
    let backends = if cfg!(target_os = "linux") {
        vec![
            "cpal-alsa",
            "cpal-pulseaudio-monitor",
            "xdg-portal-screenshot",
        ]
    } else if cfg!(target_os = "windows") {
        vec!["cpal-wasapi", "cpal-wasapi-loopback"]
    } else if cfg!(target_os = "macos") {
        vec!["cpal-coreaudio", "cpal-coreaudio-process-tap"]
    } else {
        vec![]
    };
    PlatformInfo {
        os: std::env::consts::OS,
        arch: std::env::consts::ARCH,
        capture_backends: backends,
        capabilities: platform::capabilities(),
        desktop: if cfg!(target_os = "linux") {
            platform::linux_desktop(std::env::var("XDG_CURRENT_DESKTOP").ok().as_deref())
        } else {
            None
        },
    }
}

#[tauri::command]
async fn list_audio_devices() -> NativeResult<Vec<audio::DeviceInfo>> {
    tauri::async_runtime::spawn_blocking(audio::list_input_devices)
        .await
        .map_err(|e| NativeError::Internal(e.to_string()))?
}

#[tauri::command]
async fn list_system_audio_sources() -> NativeResult<Vec<audio::DeviceInfo>> {
    tauri::async_runtime::spawn_blocking(audio::list_system_sources)
        .await
        .map_err(|e| NativeError::Internal(e.to_string()))?
}

#[tauri::command]
async fn start_level_test(
    engines: State<'_, Engines>,
    device_id: Option<String>,
    source: Option<String>,
) -> NativeResult<()> {
    let source = parse_source(source.as_deref())?;
    let engine = engines.get(source);
    let mut e = engine.lock().await;
    e.start_level_test(source, device_id)
}

#[tauri::command]
async fn stop_level_test(engines: State<'_, Engines>, source: Option<String>) -> NativeResult<()> {
    let engine = engines.get(parse_source(source.as_deref())?);
    let mut e = engine.lock().await;
    e.stop_level_test()
}

#[tauri::command]
async fn start_capture(
    engines: State<'_, Engines>,
    source: String,
    device_id: Option<String>,
    ws_url: String,
    ticket: String,
    session_id: String,
) -> NativeResult<()> {
    let source = parse_source(Some(&source))?;
    if !(16..=256).contains(&ticket.len()) {
        return Err(NativeError::InvalidArgument(
            "ticket has an invalid length".into(),
        ));
    }
    let url = uplink::validate_for_build(&ws_url, &session_id)?;
    // Checked before connecting so an invalid request never consumes a ticket.
    engine::validate_source_device(source, device_id.as_deref())?;
    let shared = engines.get(source);
    let mut e = shared.lock().await;
    // Authenticate the uplink before touching the device: if the server refuses,
    // the device is never opened.
    let ws = uplink::connect(&url, &session_id, &ticket).await?;
    let (tx, rx) = tokio::sync::mpsc::channel(FRAME_QUEUE);
    let generation = e.begin_capture(source, device_id, tx)?;
    drop(e);
    let events_engine = shared.clone();
    tauri::async_runtime::spawn(uplink::run(ws, session_id, rx, move |ev| {
        let eng = events_engine.clone();
        tauri::async_runtime::spawn(async move {
            let mut e = eng.lock().await;
            match ev {
                uplink::UplinkEvent::Closed {
                    expected: false,
                    reason,
                } => e.uplink_lost(generation, reason),
                uplink::UplinkEvent::Closed { expected: true, .. } => {}
                uplink::UplinkEvent::ServerError { code, message } => {
                    e.report_server_error(generation, &code, &message)
                }
            }
        });
    }));
    Ok(())
}

#[tauri::command]
async fn pause_capture(engines: State<'_, Engines>, source: Option<String>) -> NativeResult<()> {
    let engine = engines.get(parse_source(source.as_deref())?);
    let mut e = engine.lock().await;
    e.pause()
}

#[tauri::command]
async fn resume_capture(engines: State<'_, Engines>, source: Option<String>) -> NativeResult<()> {
    let engine = engines.get(parse_source(source.as_deref())?);
    let mut e = engine.lock().await;
    e.resume()
}

#[tauri::command]
async fn stop_capture(engines: State<'_, Engines>, source: Option<String>) -> NativeResult<()> {
    let engine = engines.get(parse_source(source.as_deref())?);
    engine.lock().await.stop(None);
    Ok(())
}

/// Explicit, user-initiated screenshot through the desktop's own dialog (portal).
#[tauri::command]
async fn take_screenshot() -> NativeResult<screenshot::CapturedScreenshot> {
    screenshot::take_screenshot(None).await
}

/// Whether an OS credential store is usable, and which providers have a saved key.
#[derive(Serialize)]
struct ByokKeyStatus {
    store_available: bool,
    saved: Vec<&'static str>,
}

async fn blocking<T: Send + 'static>(
    f: impl FnOnce() -> NativeResult<T> + Send + 'static,
) -> NativeResult<T> {
    tokio::task::spawn_blocking(f)
        .await
        .map_err(|e| NativeError::Internal(e.to_string()))?
}

#[tauri::command]
async fn byok_key_status() -> NativeResult<ByokKeyStatus> {
    blocking(|| {
        if !secrets::OsKeyStore::available() {
            return Ok(ByokKeyStatus {
                store_available: false,
                saved: vec![],
            });
        }
        let mut saved = vec![];
        for p in ["openai", "anthropic"] {
            if secrets::has(&secrets::OsKeyStore, p)? {
                saved.push(p);
            }
        }
        Ok(ByokKeyStatus {
            store_available: true,
            saved,
        })
    })
    .await
}

/// Save a key the user typed into Settings. Never logged.
#[tauri::command]
async fn byok_key_save(provider: String, key: String) -> NativeResult<()> {
    blocking(move || secrets::save(&secrets::OsKeyStore, &provider, &key)).await
}

/// Read a saved key so the webview can attach it to one session (user action).
#[tauri::command]
async fn byok_key_read(provider: String) -> NativeResult<String> {
    blocking(move || secrets::read(&secrets::OsKeyStore, &provider)).await
}

#[tauri::command]
async fn byok_key_delete(provider: String) -> NativeResult<()> {
    blocking(move || secrets::forget(&secrets::OsKeyStore, &provider)).await
}

#[tauri::command]
async fn capture_status(
    engines: State<'_, Engines>,
    source: Option<String>,
) -> NativeResult<CaptureStatus> {
    let engine = engines.get(parse_source(source.as_deref())?);
    let status = engine.lock().await.status();
    Ok(status)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info")),
        )
        .init();
    if rustls::crypto::aws_lc_rs::default_provider()
        .install_default()
        .is_err()
    {
        tracing::debug!("rustls crypto provider already installed");
    }

    let app = tauri::Builder::default()
        .manage(presenter::PresenterState::default())
        .on_page_load(|webview, payload| {
            if webview.label() == presenter::OWNER
                && payload.event() == tauri::webview::PageLoadEvent::Started
            {
                presenter::clear_on_owner_load(webview.app_handle());
            }
        })
        .setup(|app| {
            let make = |source, event: &'static str| -> SharedEngine {
                Arc::new(Mutex::new(Engine::new(Arc::new(TauriSink {
                    app: app.handle().clone(),
                    event,
                    source,
                }))))
            };
            app.manage(Engines {
                mic: make(Source::Mic, "capture://status"),
                system: make(Source::System, "capture://system-status"),
            });
            tray::setup(app);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            platform_info,
            list_audio_devices,
            list_system_audio_sources,
            start_level_test,
            stop_level_test,
            start_capture,
            pause_capture,
            resume_capture,
            stop_capture,
            capture_status,
            take_screenshot,
            byok_key_status,
            byok_key_save,
            byok_key_read,
            byok_key_delete,
            tray::hide_main_to_tray,
            presenter::presenter_open,
            presenter::presenter_update,
            presenter::presenter_close,
            presenter::presenter_snapshot,
            presenter::presenter_subscribe,
            presenter::presenter_request_screenshot,
            presenter::presenter_privacy_capability,
            presenter::presenter_open_private,
            presenter::presenter_verify_privacy,
            presenter::presenter_redact,
        ])
        .build(tauri::generate_context!());
    let app = match app {
        Ok(app) => app,
        Err(e) => {
            tracing::error!(error = %e, "failed to build the Tauri application");
            std::process::exit(1);
        }
    };
    app.run(|handle, event| {
        #[cfg(target_os = "macos")]
        if matches!(&event, tauri::RunEvent::Reopen { .. }) {
            if let Err(error) = tray::restore_main(handle) {
                tracing::warn!(%error, "failed to restore the main window");
            }
        }
        let owner_closed = match &event {
            tauri::RunEvent::WindowEvent {
                label,
                event: tauri::WindowEvent::Destroyed,
                ..
            } => {
                presenter::on_window_destroyed(handle, label);
                label == presenter::OWNER
            }
            _ => false,
        };
        if owner_closed
            || matches!(
                event,
                tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit
            )
        {
            // Never leave a microphone or system-audio capture open after the window goes away.
            if let Some(engines) = handle.try_state::<Engines>() {
                for engine in [engines.mic.clone(), engines.system.clone()] {
                    tauri::async_runtime::block_on(async move { engine.lock().await.stop(None) });
                }
            }
        }
        if owner_closed {
            handle.exit(0);
        }
    });
}
