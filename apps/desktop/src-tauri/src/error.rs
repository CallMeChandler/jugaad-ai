//! Structured command errors. Serialised to the webview as `{ code, message }`.

use serde::Serialize;

#[derive(Debug, thiserror::Error)]
pub enum NativeError {
    #[error("{0}")]
    Unsupported(String),
    #[error("{0}")]
    InvalidArgument(String),
    #[error("audio device error: {0}")]
    Device(String),
    #[error("{0}")]
    PermissionDenied(String),
    #[error("{0}")]
    Cancelled(String),
    #[error("{0}")]
    Screenshot(String),
    #[error("capture is already running")]
    Busy,
    #[error("no capture is running")]
    NotRunning,
    #[error("The presenter window is in use or closing")]
    PresenterBusy,
    #[error("uplink error: {0}")]
    Uplink(String),
    #[error("OS credential store unavailable: {0}")]
    Keyring(String),
    #[error("internal error: {0}")]
    Internal(String),
}

impl NativeError {
    pub fn code(&self) -> &'static str {
        match self {
            Self::Unsupported(_) => "unsupported",
            Self::InvalidArgument(_) => "invalid_argument",
            Self::Device(_) => "device_error",
            Self::PermissionDenied(_) => "permission_denied",
            Self::Cancelled(_) => "cancelled",
            Self::Screenshot(_) => "screenshot_failed",
            Self::Busy => "busy",
            Self::NotRunning => "not_running",
            Self::PresenterBusy => "presenter_busy",
            Self::Uplink(_) => "uplink_error",
            Self::Keyring(_) => "keyring_unavailable",
            Self::Internal(_) => "internal",
        }
    }
}

impl From<cpal::Error> for NativeError {
    fn from(e: cpal::Error) -> Self {
        match e.kind() {
            cpal::ErrorKind::PermissionDenied => {
                Self::PermissionDenied(format!("Microphone permission denied: {e}"))
            }
            _ => Self::Device(e.to_string()),
        }
    }
}

impl Serialize for NativeError {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        use serde::ser::SerializeStruct;
        let mut st = s.serialize_struct("NativeError", 2)?;
        st.serialize_field("code", self.code())?;
        st.serialize_field("message", &self.to_string())?;
        st.end()
    }
}

pub type NativeResult<T> = Result<T, NativeError>;
