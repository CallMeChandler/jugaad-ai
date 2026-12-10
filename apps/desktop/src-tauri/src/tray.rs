//! Keep the existing main webview alive while providing a native restore action.

use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};

use serde::Serialize;
use tauri::image::Image;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{TrayIcon, TrayIconBuilder};
use tauri::{App, AppHandle, Manager, WebviewWindow};
use tokio::sync::oneshot;

use crate::engine::CaptureStatus;
use crate::error::{NativeError, NativeResult};
use crate::frame::Source;
use crate::presenter::OWNER;

mod minimize;

const TRAY_ID: &str = "jugaad-main-tray";
const OPEN: &str = "jugaad-tray-open";
const QUIT: &str = "jugaad-tray-quit";
const AUDIO_OFF: &str = "Audio capture off";
const AUDIO_ACTIVE: &str = "Audio input active";

#[derive(Serialize)]
#[serde(tag = "status", rename_all = "snake_case")]
pub(crate) enum TrayHideResult {
    Hidden,
    Unavailable { reason: &'static str },
    Error { reason: &'static str },
}

#[derive(Default)]
struct AudioActivity(AtomicU8);

impl AudioActivity {
    fn is_active(&self) -> bool {
        self.0.load(Ordering::Acquire) != 0
    }

    /// Returns true if the aggregate audio indicator needs to change.
    fn update(&self, source: Source, active: bool) -> bool {
        let bit = 1 << (source as u8);
        let previous = if active {
            self.0.fetch_or(bit, Ordering::AcqRel)
        } else {
            self.0.fetch_and(!bit, Ordering::AcqRel)
        };
        let current = if active {
            previous | bit
        } else {
            previous & !bit
        };
        (previous == 0) != (current == 0)
    }
}

struct TrayState {
    icon: TrayIcon,
    status_item: MenuItem<tauri::Wry>,
    idle_image: Image<'static>,
    active_image: Image<'static>,
    activity: AudioActivity,
    hidden: AtomicBool,
}

impl TrayState {
    fn update_indicator(&self) -> tauri::Result<()> {
        let (image, label) = if self.activity.is_active() {
            (&self.active_image, AUDIO_ACTIVE)
        } else {
            (&self.idle_image, AUDIO_OFF)
        };
        self.icon.set_icon(Some(image.clone()))?;
        self.status_item.set_text(label)?;
        #[cfg(not(target_os = "linux"))]
        self.icon
            .set_tooltip(Some(format!("Jugaad AI · {label}")))?;
        Ok(())
    }
}

/// Draw a conspicuous, outlined activity badge over the application icon.
fn activity_image(icon: &Image<'_>) -> Image<'static> {
    const OUTLINE: [u8; 4] = [255, 255, 255, 255];
    const BADGE: [u8; 4] = [220, 30, 55, 255];
    let width = icon.width();
    let height = icon.height();
    let radius = (width.min(height) / 4) as i64;
    let mut rgba = icon.rgba().to_vec();
    let cx = i64::from(width) - radius - 1;
    let cy = i64::from(height) - radius - 1;
    let border = (radius / 4).max(1);
    for y in (cy - radius).max(0)..i64::from(height) {
        for x in (cx - radius).max(0)..i64::from(width) {
            let distance = (x - cx).pow(2) + (y - cy).pow(2);
            if distance <= radius.pow(2) {
                let offset = (y as usize * width as usize + x as usize) * 4;
                let color = if distance <= (radius - border).max(0).pow(2) {
                    BADGE
                } else {
                    OUTLINE
                };
                rgba[offset..offset + 4].copy_from_slice(&color);
            }
        }
    }
    Image::new_owned(rgba, width, height)
}

fn build(app: &App, icon: Image<'static>) -> tauri::Result<TrayState> {
    let open = MenuItem::with_id(app, OPEN, "Open Jugaad", true, None::<&str>)?;
    let status_item = MenuItem::new(app, AUDIO_OFF, false, None::<&str>)?;
    let quit = MenuItem::with_id(app, QUIT, "Quit Jugaad", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &status_item, &quit])?;
    let builder = TrayIconBuilder::with_id(TRAY_ID)
        .icon(icon.clone())
        .menu(&menu)
        .on_menu_event(|app, event| match event.id.as_ref() {
            OPEN => open_from_tray(app),
            QUIT => app.exit(0),
            _ => {}
        });
    #[cfg(not(target_os = "linux"))]
    let builder = {
        use tauri::tray::{MouseButton, MouseButtonState, TrayIconEvent};
        builder
            .tooltip("Jugaad AI · Audio capture off")
            .show_menu_on_left_click(false)
            .on_tray_icon_event(|tray, event| {
                if matches!(
                    event,
                    TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    }
                ) {
                    open_from_tray(tray.app_handle());
                }
            })
    };
    Ok(TrayState {
        icon: builder.build(app)?,
        status_item,
        active_image: activity_image(&icon),
        idle_image: icon,
        activity: AudioActivity::default(),
        hidden: AtomicBool::new(false),
    })
}

pub(crate) fn setup(app: &App) {
    #[cfg(target_os = "linux")]
    let Some(_indicator) = load_appindicator() else {
        tracing::warn!("system tray unavailable: GTK appindicator library missing or incompatible");
        return;
    };
    let Some(icon) = app.default_window_icon() else {
        tracing::warn!("system tray unavailable: application icon missing");
        return;
    };
    match build(app, icon.clone().to_owned()) {
        Ok(state) => {
            app.manage(state);
            minimize::start(app.handle().clone(), |app| {
                let handle = app.clone();
                tauri::async_runtime::spawn(async move {
                    let _ = hide_main_when(&handle, true).await;
                });
            });
            #[cfg(target_os = "linux")]
            watch_linux_tray(app.handle().clone());
        }
        Err(error) => tracing::warn!(%error, "system tray unavailable"),
    }
}

fn reveal_main(app: &AppHandle) -> tauri::Result<WebviewWindow> {
    let window = app
        .get_webview_window(OWNER)
        .ok_or(tauri::Error::WindowNotFound)?;
    let unminimize = window.unminimize();
    // Show even if the window manager declines the unminimize request.
    window.show()?;
    if let Some(tray) = app.try_state::<TrayState>() {
        tray.hidden.store(false, Ordering::Release);
    }
    if let Err(error) = unminimize {
        tracing::debug!(%error, "window manager did not accept main unminimize request");
    }
    Ok(window)
}

pub(crate) fn restore_main(app: &AppHandle) -> tauri::Result<()> {
    reveal_main(app)?.set_focus()
}

fn open_from_tray(app: &AppHandle) {
    if let Err(error) = restore_main(app) {
        tracing::warn!(%error, "could not restore main window from tray");
    }
}

fn reveal_if_hidden(app: &AppHandle, tray: &TrayState) {
    if tray.hidden.load(Ordering::Acquire) {
        if let Err(error) = reveal_main(app) {
            tracing::warn!(%error, "could not restore main window after a tray failure");
        }
    }
}

pub(crate) fn capture_changed(app: &AppHandle, source: Source, status: &CaptureStatus) {
    let Some(tray) = app.try_state::<TrayState>() else {
        return;
    };
    let active = matches!(status.state, "capturing" | "testing");
    if !tray.activity.update(source, active) {
        return;
    }
    // Status also arrives from the DSP thread and during engine teardown. Never
    // wait for the UI thread while an engine lock or processor exit is pending.
    let handle = app.clone();
    if let Err(error) = app.run_on_main_thread(move || {
        if let Some(tray) = handle.try_state::<TrayState>() {
            if let Err(error) = tray.update_indicator() {
                tracing::warn!(%error, "could not update the tray audio indicator");
                reveal_if_hidden(&handle, &tray);
            }
        }
    }) {
        tracing::debug!(%error, "could not schedule tray indicator update");
    }
}

pub(crate) async fn hide_main(app: &AppHandle) -> TrayHideResult {
    hide_main_when(app, false).await
}

async fn hide_main_when(app: &AppHandle, require_minimized: bool) -> TrayHideResult {
    const UNAVAILABLE: TrayHideResult = TrayHideResult::Unavailable {
        reason: "The desktop tray could not be verified. The main window is available as usual.",
    };
    if app.try_state::<TrayState>().is_none() {
        return UNAVAILABLE;
    }
    #[cfg(target_os = "linux")]
    if !linux_tray_available().await {
        return UNAVAILABLE;
    }
    let (send, receive) = oneshot::channel();
    let handle = app.clone();
    if app
        .run_on_main_thread(move || {
            let _ = send.send(hide_with_indicator(&handle, require_minimized));
        })
        .is_err()
    {
        return TrayHideResult::Error {
            reason: "Could not hide the main window.",
        };
    }
    receive.await.unwrap_or(TrayHideResult::Error {
        reason: "Could not hide the main window.",
    })
}

fn hide_with_indicator(app: &AppHandle, require_minimized: bool) -> TrayHideResult {
    let (Some(tray), Some(window)) = (app.try_state::<TrayState>(), app.get_webview_window(OWNER))
    else {
        return TrayHideResult::Error {
            reason: "Could not find the tray or main window.",
        };
    };
    // The watcher check is asynchronous; a user may have already restored it.
    if require_minimized && !window.is_minimized().unwrap_or(false) {
        return TrayHideResult::Unavailable {
            reason: "The main window is already restored.",
        };
    }
    if let Err(error) = tray.update_indicator() {
        tracing::warn!(%error, "could not update the tray audio indicator before hiding");
        reveal_if_hidden(app, &tray);
        return TrayHideResult::Error {
            reason: "Could not update the tray audio indicator.",
        };
    }
    if let Err(error) = window.hide() {
        tracing::warn!(%error, "could not hide the main window");
        return TrayHideResult::Error {
            reason: "Could not hide the main window.",
        };
    }
    tray.hidden.store(true, Ordering::Release);
    TrayHideResult::Hidden
}

#[tauri::command]
pub(crate) async fn hide_main_to_tray(
    app: AppHandle,
    caller: WebviewWindow,
) -> NativeResult<TrayHideResult> {
    if caller.label() != OWNER {
        return Err(NativeError::PermissionDenied(
            "Only the main window can use the tray command.".into(),
        ));
    }
    Ok(hide_main(&app).await)
}

// The tray framework's Linux backend panics if neither GTK3 AppIndicator
// library can load. Check the same loader paths before asking it to build.
#[cfg(target_os = "linux")]
fn load_appindicator() -> Option<libloading::Library> {
    [
        "libayatana-appindicator3.so.1",
        "libappindicator3.so.1",
        "libayatana-appindicator3.so",
        "libappindicator3.so",
    ]
    .into_iter()
    .find_map(|name| {
        // SAFETY: These are system library names used by Tauri's tray backend.
        unsafe { libloading::Library::new(name).ok() }
    })
}

#[cfg(target_os = "linux")]
async fn linux_tray_available() -> bool {
    use std::time::Duration;
    use zbus::{fdo::DBusProxy, names::BusName, Connection, Proxy};

    // A successfully constructed icon may have no desktop host. Confirm both a
    // running host and this process's registered item before hiding.
    async fn check() -> zbus::Result<bool> {
        let connection = Connection::session().await?;
        let watcher = Proxy::new(
            &connection,
            "org.kde.StatusNotifierWatcher",
            "/StatusNotifierWatcher",
            "org.kde.StatusNotifierWatcher",
        )
        .await?;
        if !watcher
            .get_property::<bool>("IsStatusNotifierHostRegistered")
            .await?
        {
            return Ok(false);
        }
        let items = watcher
            .get_property::<Vec<String>>("RegisteredStatusNotifierItems")
            .await?;
        let bus = DBusProxy::new(&connection).await?;
        for item in items {
            let service = item.split('/').next().unwrap_or_default();
            if let Ok(name) = BusName::try_from(service) {
                if bus.get_connection_unix_process_id(name).await.ok() == Some(std::process::id()) {
                    return Ok(true);
                }
            }
        }
        Ok(false)
    }

    matches!(
        tokio::time::timeout(Duration::from_millis(700), check()).await,
        Ok(Ok(true))
    )
}

#[cfg(target_os = "linux")]
fn watch_linux_tray(app: AppHandle) {
    use std::time::Duration;
    tauri::async_runtime::spawn(async move {
        let mut interval = tokio::time::interval(Duration::from_secs(2));
        loop {
            interval.tick().await;
            let Some(tray) = app.try_state::<TrayState>() else {
                return;
            };
            if tray.hidden.load(Ordering::Acquire) && !linux_tray_available().await {
                let handle = app.clone();
                if app
                    .run_on_main_thread(move || {
                        if let Some(tray) = handle.try_state::<TrayState>() {
                            reveal_if_hidden(&handle, &tray);
                        }
                    })
                    .is_err()
                {
                    return;
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn audio_activity_stays_on_while_either_input_is_open() {
        let activity = AudioActivity::default();
        assert!(!activity.is_active());
        assert!(activity.update(Source::Mic, true));
        assert!(!activity.update(Source::Mic, true));
        assert!(!activity.update(Source::System, true));
        assert!(!activity.update(Source::Mic, false));
        assert!(activity.is_active());
        assert!(activity.update(Source::System, false));
        assert!(!activity.is_active());
    }

    #[test]
    fn the_active_icon_adds_a_visible_badge_and_keeps_its_size() {
        let original = Image::new_owned(vec![0; 16 * 16 * 4], 16, 16);
        let active = activity_image(&original);
        assert_eq!((active.width(), active.height()), (16, 16));
        assert_eq!(&active.rgba()[..4], &original.rgba()[..4]);
        assert!(active
            .rgba()
            .as_chunks::<4>()
            .0
            .contains(&[220, 30, 55, 255]));
    }
}
