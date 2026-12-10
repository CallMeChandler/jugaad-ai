//! Native audio uplink: a second realtime socket authenticated with its own
//! one-use ticket and `role: "audio"`. It only sends binary frames and pings;
//! the server never streams session events to it and refuses control commands.

use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use serde_json::json;
use tokio::net::TcpStream;
use tokio::sync::mpsc;
use tokio_tungstenite::tungstenite::protocol::frame::coding::CloseCode;
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::{MaybeTlsStream, WebSocketStream};
use url::{Host, Url};

use crate::error::{NativeError, NativeResult};

type Ws = WebSocketStream<MaybeTlsStream<TcpStream>>;

const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(10);
const PING_EVERY: Duration = Duration::from_secs(15);

/// Hosts allowed for `wss://`, fixed at build time (comma separated), e.g.
/// `JUGAAD_DESKTOP_WSS_HOSTS=api.example.com`. Plain `ws://` is loopback-only.
fn allowed_wss_hosts() -> Vec<String> {
    option_env!("JUGAAD_DESKTOP_WSS_HOSTS")
        .unwrap_or("")
        .split(',')
        .map(|h| h.trim().to_ascii_lowercase())
        .filter(|h| !h.is_empty())
        .collect()
}

fn is_loopback(host: &Host<&str>) -> bool {
    match host {
        Host::Domain(d) => d.eq_ignore_ascii_case("localhost"),
        Host::Ipv4(ip) => ip.is_loopback(),
        Host::Ipv6(ip) => ip.is_loopback(),
    }
}

fn is_uuid(s: &str) -> bool {
    s.len() == 36
        && s.char_indices().all(|(i, c)| match i {
            8 | 13 | 18 | 23 => c == '-',
            _ => c.is_ascii_hexdigit(),
        })
}

/// Validate the realtime URL supplied by the webview. Rejects anything that is
/// not this session's realtime endpoint on an allowed host.
pub fn validate_ws_url(raw: &str, session_id: &str, wss_hosts: &[String]) -> NativeResult<Url> {
    let bad = |m: &str| NativeError::InvalidArgument(m.to_owned());
    if !is_uuid(session_id) {
        return Err(bad("session id must be a UUID"));
    }
    let url = Url::parse(raw).map_err(|_| bad("realtime URL is not a valid URL"))?;
    if !url.username().is_empty() || url.password().is_some() {
        return Err(bad("realtime URL must not contain credentials"));
    }
    if url.query().is_some() || url.fragment().is_some() {
        return Err(bad("realtime URL must not contain a query or fragment"));
    }
    let host = url.host().ok_or_else(|| bad("realtime URL has no host"))?;
    match url.scheme() {
        "ws" if is_loopback(&host) => {}
        "ws" => return Err(bad("unencrypted ws:// is only allowed to loopback")),
        "wss" => {
            let h = host.to_string().to_ascii_lowercase();
            if !is_loopback(&host) && !wss_hosts.contains(&h) {
                return Err(bad("realtime host is not in the build-time allowlist"));
            }
        }
        _ => return Err(bad("realtime URL must use ws or wss")),
    }
    if url.path() != format!("/v1/realtime/{session_id}") {
        return Err(bad("realtime URL path does not match the session"));
    }
    Ok(url)
}

pub fn validate_for_build(raw: &str, session_id: &str) -> NativeResult<Url> {
    validate_ws_url(raw, session_id, &allowed_wss_hosts())
}

fn envelope(session_id: &str, seq: u64, type_: &str, payload: serde_json::Value) -> String {
    json!({
        "v": 1,
        "type": type_,
        "event_id": uuid::Uuid::new_v4().to_string(),
        "session_id": session_id,
        "seq": seq,
        "payload": payload,
    })
    .to_string()
}

fn close_code(msg: &Message) -> Option<u16> {
    match msg {
        Message::Close(Some(f)) => Some(u16::from(f.code)),
        _ => None,
    }
}

pub fn describe_close(code: Option<u16>) -> String {
    match code {
        Some(4401) => "ticket rejected (expired or already used)".into(),
        Some(4403) => "origin not allowed".into(),
        Some(4408) => "server timed out waiting for the uplink".into(),
        Some(4409) => "session is not accepting audio (ended, restricted or not started)".into(),
        Some(4429) => "rate limited".into(),
        Some(c) => format!("socket closed with code {c}"),
        None => "socket closed".into(),
    }
}

/// Connect, authenticate with `role: "audio"` and confirm with a ping/pong
/// round trip (the server sends nothing else on success).
pub async fn connect(url: &Url, session_id: &str, ticket: &str) -> NativeResult<Ws> {
    let fut = async {
        let (mut ws, _resp) = tokio_tungstenite::connect_async(url.as_str())
            .await
            .map_err(|e| NativeError::Uplink(format!("connect failed: {e}")))?;
        let auth = envelope(
            session_id,
            0,
            "session.auth",
            json!({ "ticket": ticket, "role": "audio" }),
        );
        ws.send(Message::Text(auth.into()))
            .await
            .map_err(|e| NativeError::Uplink(format!("auth send failed: {e}")))?;
        ws.send(Message::Text(
            envelope(session_id, 1, "ping", json!({})).into(),
        ))
        .await
        .map_err(|e| NativeError::Uplink(format!("ping send failed: {e}")))?;
        while let Some(msg) = ws.next().await {
            let msg = msg.map_err(|e| NativeError::Uplink(format!("handshake failed: {e}")))?;
            match msg {
                Message::Text(t) => {
                    let v: serde_json::Value = serde_json::from_str(t.as_str()).unwrap_or_default();
                    match v.get("type").and_then(|t| t.as_str()) {
                        Some("pong") => return Ok(ws),
                        Some("error") => {
                            let code = v["payload"]["code"].as_str().unwrap_or("error").to_owned();
                            return Err(NativeError::Uplink(format!(
                                "server refused uplink: {code}"
                            )));
                        }
                        _ => {}
                    }
                }
                m @ Message::Close(_) => {
                    return Err(NativeError::Uplink(describe_close(close_code(&m))));
                }
                _ => {}
            }
        }
        Err(NativeError::Uplink(describe_close(None)))
    };
    tokio::time::timeout(HANDSHAKE_TIMEOUT, fut)
        .await
        .map_err(|_| NativeError::Uplink("timed out connecting to the realtime server".into()))?
}

#[derive(Debug, Clone)]
pub enum UplinkEvent {
    /// Server reported a problem with frames (e.g. source_not_active).
    ServerError { code: String, message: String },
    /// Socket ended. `expected` is true when we closed it ourselves.
    Closed { expected: bool, reason: String },
}

/// Pump frames until the sender side is dropped (normal stop) or the socket dies.
pub async fn run(
    mut ws: Ws,
    session_id: String,
    mut frames: mpsc::Receiver<Vec<u8>>,
    on_event: impl Fn(UplinkEvent) + Send + 'static,
) {
    let mut ping = tokio::time::interval(PING_EVERY);
    ping.tick().await; // first tick is immediate
    let mut seq: u64 = 2;
    loop {
        tokio::select! {
            frame = frames.recv() => match frame {
                Some(bytes) => {
                    if let Err(e) = ws.send(Message::Binary(bytes.into())).await {
                        on_event(UplinkEvent::Closed { expected: false, reason: format!("send failed: {e}") });
                        return;
                    }
                }
                None => {
                    let _ = ws.close(None).await;
                    on_event(UplinkEvent::Closed { expected: true, reason: "stopped".into() });
                    return;
                }
            },
            _ = ping.tick() => {
                let text = envelope(&session_id, seq, "ping", json!({}));
                seq += 1;
                if let Err(e) = ws.send(Message::Text(text.into())).await {
                    on_event(UplinkEvent::Closed { expected: false, reason: format!("ping failed: {e}") });
                    return;
                }
            },
            msg = ws.next() => match msg {
                Some(Ok(Message::Text(t))) => {
                    let v: serde_json::Value = serde_json::from_str(t.as_str()).unwrap_or_default();
                    if v.get("type").and_then(|t| t.as_str()) == Some("error") {
                        on_event(UplinkEvent::ServerError {
                            code: v["payload"]["code"].as_str().unwrap_or("error").to_owned(),
                            message: v["payload"]["message"].as_str().unwrap_or("").to_owned(),
                        });
                    }
                }
                Some(Ok(m @ Message::Close(_))) => {
                    let code = close_code(&m);
                    let expected = code == Some(u16::from(CloseCode::Normal));
                    on_event(UplinkEvent::Closed { expected, reason: describe_close(code) });
                    return;
                }
                Some(Ok(_)) => {}
                Some(Err(e)) => {
                    on_event(UplinkEvent::Closed { expected: false, reason: format!("socket error: {e}") });
                    return;
                }
                None => {
                    on_event(UplinkEvent::Closed { expected: false, reason: describe_close(None) });
                    return;
                }
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SID: &str = "5b0f1c2e-9a7d-4e3b-8c1f-2d3e4f5a6b7c";

    fn ok(url: &str) -> bool {
        validate_ws_url(url, SID, &["api.example.com".into()]).is_ok()
    }

    #[test]
    fn accepts_loopback_and_allowlisted_hosts() {
        assert!(ok(&format!("ws://127.0.0.1:8000/v1/realtime/{SID}")));
        assert!(ok(&format!("ws://localhost:8000/v1/realtime/{SID}")));
        assert!(ok(&format!("ws://[::1]:8000/v1/realtime/{SID}")));
        assert!(ok(&format!("wss://api.example.com/v1/realtime/{SID}")));
    }

    #[test]
    fn rejects_everything_else() {
        assert!(
            !ok(&format!("ws://evil.example/v1/realtime/{SID}")),
            "plain ws off-box"
        );
        assert!(
            !ok(&format!("wss://evil.example/v1/realtime/{SID}")),
            "host not allowlisted"
        );
        assert!(
            !ok(&format!("http://127.0.0.1:8000/v1/realtime/{SID}")),
            "scheme"
        );
        assert!(
            !ok(&format!("ws://127.0.0.1:8000/v1/realtime/{SID}?t=x")),
            "query"
        );
        assert!(
            !ok(&format!("ws://u:p@127.0.0.1:8000/v1/realtime/{SID}")),
            "credentials"
        );
        assert!(
            !ok("ws://127.0.0.1:8000/v1/realtime/5b0f1c2e-0000-4e3b-8c1f-2d3e4f5a6b7c"),
            "other session"
        );
        assert!(!ok(&format!("ws://127.0.0.1:8000/v1/other/{SID}")), "path");
        assert!(
            validate_ws_url("ws://127.0.0.1/v1/realtime/x", "x", &[]).is_err(),
            "non-uuid"
        );
        assert!(!ok("not a url"));
    }

    #[test]
    fn auth_envelope_shape() {
        let v: serde_json::Value = serde_json::from_str(&envelope(
            SID,
            0,
            "session.auth",
            json!({"ticket": "t", "role": "audio"}),
        ))
        .expect("json");
        assert_eq!(v["v"], 1);
        assert_eq!(v["type"], "session.auth");
        assert_eq!(v["payload"]["role"], "audio");
        assert!(is_uuid(v["event_id"].as_str().expect("event id")));
    }
}
