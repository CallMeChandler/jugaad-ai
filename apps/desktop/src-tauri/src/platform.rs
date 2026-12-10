//! What this build can capture on this operating system, and how honestly we can
//! say so. `untested` means implemented against documented OS/cpal behaviour but not
//! yet run on real hardware for that OS (see docs/HARDWARE_TEST_MATRIX.md). The UI
//! shows these states verbatim; it never presents `untested` as working.

use serde::Serialize;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Support {
    Available,
    Untested,
    Unavailable,
}

#[derive(Debug, Clone, Serialize)]
pub struct Capability {
    pub status: Support,
    pub method: &'static str,
    pub detail: &'static str,
}

#[derive(Debug, Clone, Serialize)]
pub struct Capabilities {
    pub microphone: Capability,
    pub system_audio: Capability,
    pub screenshot: Capability,
}

const fn cap(status: Support, method: &'static str, detail: &'static str) -> Capability {
    Capability {
        status,
        method,
        detail,
    }
}

pub fn capabilities_for(os: &str) -> Capabilities {
    match os {
        "linux" => Capabilities {
            microphone: cap(
                Support::Available,
                "cpal_alsa",
                "Microphone through ALSA, served by PipeWire or PulseAudio.",
            ),
            system_audio: cap(
                Support::Available,
                "pulse_monitor",
                "Sound playing on an output you choose, through its PulseAudio/PipeWire monitor.",
            ),
            screenshot: cap(
                Support::Available,
                "xdg_portal",
                "Your desktop's screenshot portal asks what to capture.",
            ),
        },
        "windows" => Capabilities {
            microphone: cap(
                Support::Untested,
                "cpal_wasapi",
                "Implemented with WASAPI but not yet tested on Windows hardware.",
            ),
            system_audio: cap(
                Support::Untested,
                "wasapi_loopback",
                "Sound playing on an output you choose, through WASAPI loopback. Not yet tested on Windows hardware.",
            ),
            screenshot: cap(
                Support::Untested,
                "webview_display_media",
                "Uses the WebView2 screen picker; not yet tested. Choosing an image file always works.",
            ),
        },
        "macos" => Capabilities {
            microphone: cap(
                Support::Untested,
                "cpal_coreaudio",
                "Needs macOS 14.2 or later and microphone permission. Not yet tested on a Mac.",
            ),
            system_audio: cap(
                Support::Untested,
                "coreaudio_process_tap",
                "Needs macOS 14.6 or later and the system audio recording permission. Not yet tested on a Mac.",
            ),
            screenshot: cap(
                Support::Untested,
                "webview_display_media",
                "Uses the WebKit screen picker where available; not yet tested. Choosing an image file always works.",
            ),
        },
        _ => Capabilities {
            microphone: cap(
                Support::Unavailable,
                "none",
                "Native capture is not built for this operating system.",
            ),
            system_audio: cap(
                Support::Unavailable,
                "none",
                "System-audio capture is not available on this operating system.",
            ),
            screenshot: cap(
                Support::Unavailable,
                "none",
                "Choose an image file or paste one instead.",
            ),
        },
    }
}

pub fn capabilities() -> Capabilities {
    capabilities_for(std::env::consts::OS)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::audio::{system_audio_method, SystemAudioMethod};

    #[test]
    fn only_linux_claims_availability() {
        for os in ["windows", "macos", "freebsd", "ios"] {
            let c = capabilities_for(os);
            for item in [&c.microphone, &c.system_audio, &c.screenshot] {
                assert_ne!(item.status, Support::Available, "{os}: {}", item.method);
            }
        }
        let linux = capabilities_for("linux");
        assert_eq!(linux.system_audio.status, Support::Available);
    }

    #[test]
    fn untested_details_say_so() {
        for os in ["windows", "macos"] {
            let c = capabilities_for(os);
            for item in [&c.microphone, &c.system_audio, &c.screenshot] {
                assert!(
                    item.detail.contains("not yet tested")
                        || item.detail.contains("Not yet tested")
                );
            }
        }
    }

    #[test]
    fn reported_system_audio_matches_the_compiled_adapter() {
        let c = capabilities();
        let expected = match system_audio_method() {
            SystemAudioMethod::MonitorSource => "pulse_monitor",
            SystemAudioMethod::OutputLoopback if cfg!(target_os = "windows") => "wasapi_loopback",
            SystemAudioMethod::OutputLoopback => "coreaudio_process_tap",
            SystemAudioMethod::Unavailable => "none",
        };
        assert_eq!(c.system_audio.method, expected);
    }
}
