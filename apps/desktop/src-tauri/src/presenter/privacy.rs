//! Platform capability for the fixed Presenter window.

use serde::Serialize;

use crate::error::{NativeError, NativeResult};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
enum PrivacySupport {
    #[cfg(any(target_os = "windows", test))]
    Native,
    #[cfg(any(target_os = "linux", test))]
    Manual,
    Unsupported,
}

#[derive(Clone, Copy, Serialize)]
pub(crate) struct PresenterPrivacyCapability {
    support: PrivacySupport,
    reason: &'static str,
}

impl PresenterPrivacyCapability {
    const fn new(support: PrivacySupport, reason: &'static str) -> Self {
        Self { support, reason }
    }

    pub(super) fn require_approval(self, organizer_approved: bool) -> NativeResult<Self> {
        if !organizer_approved {
            return Err(NativeError::PermissionDenied(
                "Organizer approval is required for Presenter privacy.".into(),
            ));
        }
        if self.support == PrivacySupport::Unsupported {
            return Err(NativeError::Unsupported(self.reason.into()));
        }
        Ok(self)
    }

    pub(super) fn prepare(self, window: &tauri::WebviewWindow) -> NativeResult<()> {
        if window.label() != super::PRESENTER {
            return Err(NativeError::PermissionDenied(
                "Presenter privacy applies only to the Presenter window.".into(),
            ));
        }
        match self.support {
            #[cfg(any(target_os = "linux", test))]
            PrivacySupport::Manual => Ok(()),
            PrivacySupport::Unsupported => Err(NativeError::Unsupported(self.reason.into())),
            #[cfg(target_os = "windows")]
            PrivacySupport::Native => windows::prepare(window),
            #[cfg(all(test, not(target_os = "windows")))]
            PrivacySupport::Native => Err(NativeError::Unsupported(self.reason.into())),
        }
    }
}

#[cfg(target_os = "windows")]
pub(super) fn capability() -> PresenterPrivacyCapability {
    windows::capability()
}

#[cfg(target_os = "linux")]
pub(super) fn capability() -> PresenterPrivacyCapability {
    let session = std::env::var("XDG_SESSION_TYPE").ok();
    let desktop = std::env::var("XDG_CURRENT_DESKTOP").ok();
    linux_capability(session.as_deref(), desktop.as_deref())
}

#[cfg(not(any(target_os = "windows", target_os = "linux")))]
pub(super) fn capability() -> PresenterPrivacyCapability {
    PresenterPrivacyCapability::new(
        PrivacySupport::Unsupported,
        if cfg!(target_os = "macos") {
            "macOS does not provide dependable window exclusion from modern screen sharing. Use a separate approved display or a selected window."
        } else {
            "Same-display Presenter privacy is unavailable on this platform."
        },
    )
}

#[cfg(any(target_os = "linux", test))]
fn linux_capability(session: Option<&str>, desktop: Option<&str>) -> PresenterPrivacyCapability {
    match session {
        Some("wayland") if crate::platform::linux_desktop(desktop) == Some("kde") => {
            PresenterPrivacyCapability::new(
                PrivacySupport::Manual,
                "Supported KDE Plasma versions provide a window setting for compositor capture. Apply it in KDE and check your meeting's actual share preview.",
            )
        }
        Some("x11") => PresenterPrivacyCapability::new(
            PrivacySupport::Unsupported,
            "X11 has no reliable per-window capture protection. Use a separate approved display or a selected window.",
        ),
        Some("wayland") => PresenterPrivacyCapability::new(
            PrivacySupport::Unsupported,
            "This Wayland desktop has no supported Presenter privacy workflow. Use a separate approved display or a selected window.",
        ),
        _ => PresenterPrivacyCapability::new(
            PrivacySupport::Unsupported,
            "The Linux desktop session could not be identified. Use a separate approved display or a selected window.",
        ),
    }
}

#[cfg(any(target_os = "windows", test))]
fn windows_capability(version: Option<(u32, u32, u32)>) -> PresenterPrivacyCapability {
    match version {
        Some(version) if version >= (10, 0, 19041) => PresenterPrivacyCapability::new(
            PrivacySupport::Native,
            "Windows can exclude Presenter from supported capture methods. Check the meeting's actual share preview because some capture methods can still include it.",
        ),
        Some(_) => PresenterPrivacyCapability::new(
            PrivacySupport::Unsupported,
            "Presenter capture exclusion requires Windows 10 version 2004 or later. Older versions offer limited blanking in compatible captures.",
        ),
        None => PresenterPrivacyCapability::new(
            PrivacySupport::Unsupported,
            "The Windows version could not be verified. Same-display Presenter privacy is unavailable.",
        ),
    }
}

#[cfg(target_os = "windows")]
mod windows {
    use std::mem::size_of;

    use ::windows::Wdk::System::SystemServices::RtlGetVersion;
    use ::windows::Win32::Foundation::STATUS_SUCCESS;
    use ::windows::Win32::System::SystemInformation::OSVERSIONINFOW;
    use ::windows::Win32::UI::WindowsAndMessaging::{
        SetWindowDisplayAffinity, WDA_EXCLUDEFROMCAPTURE,
    };

    use super::{windows_capability, NativeError, NativeResult, PresenterPrivacyCapability};

    pub(super) fn capability() -> PresenterPrivacyCapability {
        let mut version = OSVERSIONINFOW {
            dwOSVersionInfoSize: size_of::<OSVERSIONINFOW>() as u32,
            ..OSVERSIONINFOW::default()
        };
        // SAFETY: The structure is initialized, sized as required, and writable.
        let status = unsafe { RtlGetVersion(&mut version) };
        windows_capability((status == STATUS_SUCCESS).then_some((
            version.dwMajorVersion,
            version.dwMinorVersion,
            version.dwBuildNumber,
        )))
    }

    pub(super) fn prepare(window: &tauri::WebviewWindow) -> NativeResult<()> {
        let hwnd = window.hwnd().map_err(|_| {
            NativeError::Internal("Could not get the native Presenter window.".into())
        })?;
        // SAFETY: The handle belongs to the fixed, top-level app window. The Win32
        // call checks the handle and returns failure if it can no longer be used.
        // Tauri's built-in setter dispatches this request but discards the OS result.
        unsafe { SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE) }.map_err(|error| {
            NativeError::Internal(format!(
                "Windows rejected Presenter capture protection (0x{:08X}).",
                error.code().0 as u32
            ))
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn linux_manual_setup_is_specific_to_kde_wayland() {
        assert_eq!(
            linux_capability(Some("wayland"), Some("KDE")).support,
            PrivacySupport::Manual
        );
        for (session, desktop) in [
            (Some("x11"), Some("KDE")),
            (Some("wayland"), Some("GNOME")),
            (Some("wayland"), None),
            (None, Some("KDE")),
        ] {
            assert_eq!(
                linux_capability(session, desktop).support,
                PrivacySupport::Unsupported
            );
        }
    }

    #[test]
    fn windows_requires_a_verified_build_with_exclusion_support() {
        for version in [None, Some((6, 3, 9600)), Some((10, 0, 19040))] {
            assert_eq!(
                windows_capability(version).support,
                PrivacySupport::Unsupported
            );
        }
        for version in [(10, 0, 19041), (10, 0, 26100), (11, 0, 1)] {
            assert_eq!(
                windows_capability(Some(version)).support,
                PrivacySupport::Native
            );
        }
    }

    #[test]
    fn private_open_requires_approval_and_supported_capability() {
        let manual = linux_capability(Some("wayland"), Some("KDE"));
        assert!(matches!(
            manual.require_approval(false),
            Err(NativeError::PermissionDenied(_))
        ));
        assert!(manual.require_approval(true).is_ok());
        assert!(matches!(
            windows_capability(None).require_approval(true),
            Err(NativeError::Unsupported(_))
        ));
    }
}
