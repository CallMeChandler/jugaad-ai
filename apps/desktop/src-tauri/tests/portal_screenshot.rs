//! Screenshot permission/denial paths against a fake xdg-desktop-portal.
//!
//! Each test starts a private `dbus-daemon` (never the user's session bus) and
//! serves a minimal `org.freedesktop.portal.Screenshot` that answers with a
//! scripted `org.freedesktop.portal.Request.Response`. No real screen is
//! captured. Skipped (with a message) when `dbus-daemon` is not installed.
#![cfg(target_os = "linux")]

use std::collections::HashMap;
use std::io::{BufRead, BufReader};
use std::process::{Child, Command, Stdio};

use jugaad_desktop_lib::screenshot::take_screenshot;
use zbus::message::Header;
use zbus::{ObjectPath, OwnedObjectPath, OwnedVariant, Variant};

struct Bus {
    child: Child,
    address: String,
}

impl Drop for Bus {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// Minimal bus config: no `<servicedir>`/`<standard_session_servicedirs/>`, so the
/// daemon can never auto-start real services (such as the desktop's own portal,
/// which could show a real screenshot dialog). Only our fake owns portal names.
const BUS_CONFIG: &str = r#"<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:tmpdir=/tmp</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"#;

fn private_bus() -> Option<Bus> {
    let dir = std::env::temp_dir().join(format!("jugaad-bus-{}", uuid::Uuid::new_v4()));
    std::fs::create_dir_all(&dir).ok()?;
    let config = dir.join("bus.conf");
    std::fs::write(&config, BUS_CONFIG).ok()?;
    let mut child = Command::new("dbus-daemon")
        .arg(format!("--config-file={}", config.display()))
        .args(["--nofork", "--nopidfile", "--print-address=1"])
        // No display or session variables: nothing on this bus can reach the desktop.
        .env_clear()
        .env("PATH", std::env::var_os("PATH").unwrap_or_default())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let mut line = String::new();
    BufReader::new(child.stdout.take()?)
        .read_line(&mut line)
        .ok()?;
    let _ = std::fs::remove_dir_all(&dir);
    Some(Bus {
        child,
        address: line.trim().to_string(),
    })
}

#[derive(Clone)]
enum Script {
    Success(String),
    Respond(u32),
}

struct FakeScreenshot {
    script: Script,
}

#[zbus::interface(name = "org.freedesktop.portal.Screenshot")]
impl FakeScreenshot {
    async fn screenshot(
        &self,
        #[zbus(header)] header: Header<'_>,
        #[zbus(connection)] conn: &zbus::Connection,
        _parent_window: &str,
        options: HashMap<String, OwnedVariant>,
    ) -> zbus::fdo::Result<OwnedObjectPath> {
        // A real portal only shows its dialog for interactive requests from Jugaad.
        let interactive = options
            .get("interactive")
            .and_then(|v| bool::try_from(v).ok())
            .unwrap_or(false);
        assert!(
            interactive,
            "Jugaad must always request an interactive screenshot"
        );
        let token = options
            .get("handle_token")
            .and_then(|v| <&str>::try_from(v).ok())
            .unwrap_or_default()
            .to_string();
        let sender = header
            .sender()
            .map(|s| s.as_str().trim_start_matches(':').replace('.', "_"))
            .unwrap_or_default();
        let path = format!("/org/freedesktop/portal/desktop/request/{sender}/{token}");
        let reply = OwnedObjectPath::try_from(path.clone()).map_err(zbus::fdo::Error::from)?;
        let conn = conn.clone();
        let script = self.script.clone();
        tokio::spawn(async move {
            tokio::time::sleep(std::time::Duration::from_millis(20)).await;
            let mut results: HashMap<&str, Variant<'_>> = HashMap::new();
            let code = match &script {
                Script::Success(uri) => {
                    results.insert("uri", Variant::from(uri.as_str()));
                    0u32
                }
                Script::Respond(code) => *code,
            };
            let path = ObjectPath::try_from(path.as_str()).unwrap();
            conn.emit_signal(
                None::<&str>,
                path,
                "org.freedesktop.portal.Request",
                "Response",
                &(code, results),
            )
            .await
            .unwrap();
        });
        Ok(reply)
    }

    #[zbus(property, name = "version")]
    fn version(&self) -> u32 {
        2
    }
}

async fn portal(bus: &Bus, script: Script) -> zbus::Connection {
    zbus::connection::Builder::address(bus.address.as_str())
        .name("org.freedesktop.portal.Desktop")
        .serve_at("/org/freedesktop/portal/desktop", FakeScreenshot { script })
        .build()
        .await
        .unwrap()
}

async fn client(bus: &Bus) -> zbus::Connection {
    zbus::connection::Builder::address(bus.address.as_str())
        .build()
        .await
        .unwrap()
}

macro_rules! bus_or_skip {
    () => {
        match private_bus() {
            Some(bus) => bus,
            None => {
                eprintln!("skipped: dbus-daemon is not available");
                return;
            }
        }
    };
}

#[tokio::test]
async fn success_returns_the_selected_image() {
    let bus = bus_or_skip!();
    let dir = std::env::temp_dir().join(format!("jugaad-portal-{}", uuid::Uuid::new_v4()));
    std::fs::create_dir_all(&dir).unwrap();
    let file = dir.join("Screenshot.png");
    std::fs::write(&file, b"\x89PNG\r\n\x1a\nfake-pixels").unwrap();
    let uri = url::Url::from_file_path(&file).unwrap().to_string();
    let _portal = portal(&bus, Script::Success(uri)).await;
    let shot = take_screenshot(Some(client(&bus).await)).await.unwrap();
    assert_eq!(shot.mime, "image/png");
    assert_eq!(shot.path, file.to_string_lossy());
    assert!(
        file.exists(),
        "the user's saved screenshot is never deleted"
    );
    std::fs::remove_dir_all(&dir).unwrap();
}

#[tokio::test]
async fn user_cancel_is_reported_as_cancelled() {
    let bus = bus_or_skip!();
    let _portal = portal(&bus, Script::Respond(1)).await;
    let err = take_screenshot(Some(client(&bus).await)).await.unwrap_err();
    assert_eq!(err.code(), "cancelled");
    assert!(err.to_string().contains("Nothing was captured"));
}

#[tokio::test]
async fn portal_refusal_is_reported_as_permission_denied() {
    let bus = bus_or_skip!();
    let _portal = portal(&bus, Script::Respond(2)).await;
    let err = take_screenshot(Some(client(&bus).await)).await.unwrap_err();
    assert_eq!(err.code(), "permission_denied");
    assert!(err.to_string().contains("choose an image file"));
}

#[tokio::test]
async fn missing_portal_falls_back_with_a_clear_message() {
    let bus = bus_or_skip!();
    let err = take_screenshot(Some(client(&bus).await)).await.unwrap_err();
    assert_eq!(err.code(), "unsupported");
    assert!(err.to_string().contains("image file"));
}

#[tokio::test]
async fn non_image_result_is_rejected() {
    let bus = bus_or_skip!();
    let dir = std::env::temp_dir().join(format!("jugaad-portal-{}", uuid::Uuid::new_v4()));
    std::fs::create_dir_all(&dir).unwrap();
    let file = dir.join("not-an-image.png");
    std::fs::write(&file, b"<svg onload=alert(1)>").unwrap();
    let uri = url::Url::from_file_path(&file).unwrap().to_string();
    let _portal = portal(&bus, Script::Success(uri)).await;
    let err = take_screenshot(Some(client(&bus).await)).await.unwrap_err();
    assert_eq!(err.code(), "screenshot_failed");
    std::fs::remove_dir_all(&dir).unwrap();
}
