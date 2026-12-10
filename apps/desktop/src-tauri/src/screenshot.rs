//! User-initiated screenshots through the OS-provided interface.
//!
//! Linux: the xdg-desktop-portal `Screenshot` interface with `interactive=true`,
//! so the desktop shows its own screenshot dialog and the user chooses what to
//! capture (or cancels). Jugaad never captures the screen silently, on a
//! schedule, or in the background; every capture starts from a button press and
//! ends in an in-app preview the user must confirm before anything is uploaded.
//!
//! Other platforms: not implemented yet (documented limitation); the UI falls
//! back to choosing or pasting an image file.

use serde::Serialize;

use crate::error::{NativeError, NativeResult};

/// Same cap as the backend's snapshot limit.
pub const MAX_SCREENSHOT_BYTES: u64 = 8 * 1024 * 1024;

#[derive(Debug, Serialize)]
pub struct CapturedScreenshot {
    /// Where the desktop's screenshot service saved the file. Jugaad does not
    /// delete it (it belongs to the user); the UI shows this path.
    pub path: String,
    pub mime: &'static str,
    /// Base64 image bytes, for the in-app preview.
    pub data_base64: String,
}

pub fn sniff_image(bytes: &[u8]) -> Option<&'static str> {
    if bytes.starts_with(b"\x89PNG\r\n\x1a\n") {
        Some("image/png")
    } else if bytes.starts_with(b"\xff\xd8\xff") {
        Some("image/jpeg")
    } else if bytes.len() >= 12 && &bytes[..4] == b"RIFF" && &bytes[8..12] == b"WEBP" {
        Some("image/webp")
    } else {
        None
    }
}

/// Read the screenshot the portal saved, with type and size checks.
pub fn read_screenshot_uri(uri: &str) -> NativeResult<CapturedScreenshot> {
    use base64::Engine as _;
    use std::io::Read as _;

    let url = url::Url::parse(uri)
        .map_err(|_| NativeError::Screenshot("The desktop returned an invalid location.".into()))?;
    if url.scheme() != "file" {
        return Err(NativeError::Screenshot(
            "The desktop returned a non-local screenshot location.".into(),
        ));
    }
    let path = url.to_file_path().map_err(|_| {
        NativeError::Screenshot("The desktop returned an invalid file path.".into())
    })?;
    let file = std::fs::File::open(&path)
        .map_err(|e| NativeError::Screenshot(format!("Cannot open the screenshot file: {e}")))?;
    let meta = file
        .metadata()
        .map_err(|e| NativeError::Screenshot(format!("Cannot read the screenshot file: {e}")))?;
    if !meta.is_file() {
        return Err(NativeError::Screenshot(
            "The screenshot location is not a file.".into(),
        ));
    }
    if meta.len() > MAX_SCREENSHOT_BYTES {
        return Err(NativeError::Screenshot(
            "The screenshot is larger than 8 MB; capture a smaller area.".into(),
        ));
    }
    let mut bytes = Vec::with_capacity(meta.len() as usize);
    file.take(MAX_SCREENSHOT_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(|e| NativeError::Screenshot(format!("Cannot read the screenshot file: {e}")))?;
    if bytes.len() as u64 > MAX_SCREENSHOT_BYTES {
        return Err(NativeError::Screenshot(
            "The screenshot is larger than 8 MB; capture a smaller area.".into(),
        ));
    }
    let mime = sniff_image(&bytes).ok_or_else(|| {
        NativeError::Screenshot(
            "The desktop returned a file that is not a PNG, JPEG or WebP image.".into(),
        )
    })?;
    Ok(CapturedScreenshot {
        path: path.to_string_lossy().into_owned(),
        mime,
        data_base64: base64::engine::general_purpose::STANDARD.encode(&bytes),
    })
}

/// Ask the desktop portal for an interactive screenshot. `connection` overrides
/// the session bus (tests run a fake portal on a private bus).
#[cfg(target_os = "linux")]
pub async fn take_screenshot(
    connection: Option<ashpd::zbus::Connection>,
) -> NativeResult<CapturedScreenshot> {
    use ashpd::desktop::screenshot::Screenshot;
    use ashpd::desktop::ResponseError;

    let request = Screenshot::request()
        .interactive(true)
        .modal(true)
        .connection(connection)
        .send()
        .await;
    let response = match request {
        Ok(req) => req.response(),
        Err(e) => Err(e),
    };
    match response {
        Ok(shot) => read_screenshot_uri(shot.uri().as_str()),
        Err(ashpd::Error::Response(ResponseError::Cancelled)) => Err(NativeError::Cancelled(
            "Screenshot cancelled. Nothing was captured.".into(),
        )),
        Err(ashpd::Error::Response(ResponseError::Other)) => Err(NativeError::PermissionDenied(
            "The desktop did not allow the screenshot. Check your system's screenshot \
             permission for Jugaad, or choose an image file instead."
                .into(),
        )),
        Err(ashpd::Error::PortalNotFound(_)) => Err(NativeError::Unsupported(
            "This desktop has no screenshot portal. Choose or paste an image file instead.".into(),
        )),
        Err(e) => {
            tracing::warn!(error = %e, "screenshot portal request failed");
            Err(NativeError::Unsupported(
                "The desktop screenshot service is not available. Choose or paste an image file \
                 instead."
                    .into(),
            ))
        }
    }
}

#[cfg(not(target_os = "linux"))]
pub async fn take_screenshot(_connection: Option<()>) -> NativeResult<CapturedScreenshot> {
    Err(NativeError::Unsupported(
        "Native screenshots are not implemented on this platform yet. Choose or paste an image \
         file instead."
            .into(),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_file(name: &str, bytes: &[u8]) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("jugaad-shot-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let p = dir.join(name);
        std::fs::write(&p, bytes).unwrap();
        p
    }

    #[test]
    fn sniffs_only_supported_images() {
        assert_eq!(sniff_image(b"\x89PNG\r\n\x1a\n...."), Some("image/png"));
        assert_eq!(sniff_image(b"\xff\xd8\xff\xe0"), Some("image/jpeg"));
        assert_eq!(sniff_image(b"RIFF\0\0\0\0WEBPVP8 "), Some("image/webp"));
        assert_eq!(sniff_image(b"GIF89a"), None);
        assert_eq!(sniff_image(b"<svg"), None);
    }

    #[test]
    fn reads_local_png() {
        let p = temp_file("shot.png", b"\x89PNG\r\n\x1a\nrest");
        let uri = url::Url::from_file_path(&p).unwrap();
        let shot = read_screenshot_uri(uri.as_str()).unwrap();
        assert_eq!(shot.mime, "image/png");
        assert_eq!(shot.path, p.to_string_lossy());
        assert!(!shot.data_base64.is_empty());
        std::fs::remove_dir_all(p.parent().unwrap()).unwrap();
    }

    #[test]
    fn rejects_remote_non_image_missing_and_oversize() {
        for uri in [
            "https://example.com/a.png",
            "not a uri",
            "file:///nonexistent/jugaad.png",
        ] {
            assert_eq!(
                read_screenshot_uri(uri).unwrap_err().code(),
                "screenshot_failed"
            );
        }
        let p = temp_file("x.txt", b"hello");
        let uri = url::Url::from_file_path(&p).unwrap();
        assert_eq!(
            read_screenshot_uri(uri.as_str()).unwrap_err().code(),
            "screenshot_failed"
        );
        let big = temp_file("big.png", &vec![0u8; (MAX_SCREENSHOT_BYTES + 1) as usize]);
        let uri = url::Url::from_file_path(&big).unwrap();
        let err = read_screenshot_uri(uri.as_str()).unwrap_err();
        assert!(err.to_string().contains("8 MB"));
        std::fs::remove_dir_all(p.parent().unwrap()).unwrap();
        std::fs::remove_dir_all(big.parent().unwrap()).unwrap();
    }
}
