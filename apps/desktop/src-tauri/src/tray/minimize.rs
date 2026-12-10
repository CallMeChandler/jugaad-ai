use std::time::Duration;

use tauri::{AppHandle, Manager, WebviewWindow};

const POLL_INTERVAL: Duration = Duration::from_millis(110);

pub(super) fn start(app: AppHandle, on_minimized: impl Fn(&AppHandle) + Send + Sync + 'static) {
    let Some(main) = app.get_webview_window("main") else {
        return;
    };
    if !can_observe_minimize(&main) {
        return;
    }

    // Tauri has no dedicated minimize event. Query the native state and notify only
    // when it changes to minimized. Once the main window closes, the observer ends.
    tauri::async_runtime::spawn(async move {
        let mut was_minimized = false;
        while let Some(main) = app.get_webview_window("main") {
            if let Ok(is_minimized) = main.is_minimized() {
                if is_minimized && !was_minimized {
                    on_minimized(&app);
                }
                was_minimized = is_minimized;
            }
            tokio::time::sleep(POLL_INTERVAL).await;
        }
    });
}

#[cfg(any(target_os = "windows", target_os = "macos"))]
fn can_observe_minimize(_: &WebviewWindow) -> bool {
    true
}

#[cfg(target_os = "linux")]
fn can_observe_minimize(window: &WebviewWindow) -> bool {
    use raw_window_handle::HasDisplayHandle;

    window
        .display_handle()
        .is_ok_and(|handle| is_x11_display(handle.as_raw()))
}

#[cfg(target_os = "linux")]
fn is_x11_display(display: raw_window_handle::RawDisplayHandle) -> bool {
    use raw_window_handle::RawDisplayHandle;

    // Wayland's xdg-shell does not notify clients of changes to minimized state.
    matches!(
        display,
        RawDisplayHandle::Xlib(_) | RawDisplayHandle::Xcb(_)
    )
}

#[cfg(not(any(target_os = "windows", target_os = "macos", target_os = "linux")))]
fn can_observe_minimize(_: &WebviewWindow) -> bool {
    false
}

#[cfg(all(test, target_os = "linux"))]
mod tests {
    use std::ptr::NonNull;

    use raw_window_handle::{
        RawDisplayHandle, WaylandDisplayHandle, XcbDisplayHandle, XlibDisplayHandle,
    };

    use super::is_x11_display;

    #[test]
    fn linux_observer_requires_an_x11_display() {
        assert!(is_x11_display(RawDisplayHandle::Xlib(
            XlibDisplayHandle::new(None, 0)
        )));
        assert!(is_x11_display(RawDisplayHandle::Xcb(
            XcbDisplayHandle::new(None, 0)
        )));
        assert!(!is_x11_display(RawDisplayHandle::Wayland(
            WaylandDisplayHandle::new(NonNull::dangling())
        )));
    }
}
