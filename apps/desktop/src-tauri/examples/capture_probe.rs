//! Hardware probe for the native capture path (no GUI).
//!
//!   cargo run --example capture_probe -- list
//!   cargo run --example capture_probe -- level [DEVICE_ID] [SECONDS]
//!   cargo run --example capture_probe -- uplink WS_URL SESSION_ID DEVICE_ID|default SECONDS
//!     (ticket is read from the JUGAAD_PROBE_TICKET env var so it is not in argv)
//!
//! Prints JSON lines. Only levels/counters are printed; no audio is written anywhere.

use std::sync::{Arc, Mutex};
use std::time::Duration;

use jugaad_desktop_lib::engine::{CaptureStatus, Engine, StatusSink, FRAME_QUEUE};
use jugaad_desktop_lib::frame::Source;
use jugaad_desktop_lib::{audio, uplink};

#[derive(Default)]
struct Last(Mutex<Option<CaptureStatus>>, Mutex<u32>);
impl StatusSink for Last {
    fn emit(&self, s: &CaptureStatus) {
        if std::env::var_os("JUGAAD_PROBE_VERBOSE").is_some() {
            println!(
                "{}",
                serde_json::json!({ "tag": "event", "state": s.state, "level_dbfs": s.level_dbfs })
            );
        }
        *self.0.lock().expect("lock") = Some(s.clone());
        *self.1.lock().expect("lock") += 1;
    }
}

fn print_status(tag: &str, sink: &Last) {
    let s = sink.0.lock().expect("lock").clone();
    println!(
        "{}",
        serde_json::json!({ "tag": tag, "status": s, "events": *sink.1.lock().expect("lock") })
    );
}

fn device_arg(a: Option<&String>) -> Option<String> {
    a.filter(|s| s.as_str() != "default").cloned()
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("list") => {
            for d in audio::list_input_devices()? {
                println!("{}", serde_json::to_string(&d)?);
            }
        }
        Some("level") => {
            let secs: u64 = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(2);
            let sink = Arc::new(Last::default());
            let mut engine = Engine::new(sink.clone());
            engine.start_level_test(Source::Mic, device_arg(args.get(1)))?;
            for i in 0..secs * 2 {
                tokio::time::sleep(Duration::from_millis(500)).await;
                print_status(&format!("t+{}ms", (i + 1) * 500), &sink);
            }
            engine.stop_level_test()?;
            print_status("stopped", &sink);
        }
        Some("uplink") => {
            let url = args.get(1).ok_or("ws url")?;
            let sid = args.get(2).ok_or("session id")?;
            let device = device_arg(args.get(3));
            let secs: u64 = args.get(4).and_then(|s| s.parse().ok()).unwrap_or(3);
            let ticket = std::env::var("JUGAAD_PROBE_TICKET")?;
            let _ = rustls::crypto::aws_lc_rs::default_provider().install_default();
            let url = uplink::validate_for_build(url, sid)?;
            let ws = uplink::connect(&url, sid, &ticket).await?;
            println!("{}", serde_json::json!({ "tag": "uplink_authenticated" }));
            let sink = Arc::new(Last::default());
            let mut engine = Engine::new(sink.clone());
            let (tx, rx) = tokio::sync::mpsc::channel(FRAME_QUEUE);
            engine.begin_capture(Source::Mic, device, tx)?;
            let events = Arc::new(Mutex::new(Vec::<String>::new()));
            let ev2 = events.clone();
            let pump = tokio::spawn(uplink::run(ws, sid.clone(), rx, move |e| {
                ev2.lock().expect("lock").push(format!("{e:?}"));
            }));
            let half = Duration::from_millis(secs * 500);
            tokio::time::sleep(half).await;
            print_status("capturing", &sink);
            engine.pause()?;
            print_status("paused", &sink);
            tokio::time::sleep(Duration::from_millis(500)).await;
            engine.resume()?;
            tokio::time::sleep(half).await;
            print_status("resumed", &sink);
            engine.stop(None);
            pump.await?;
            print_status("stopped", &sink);
            println!(
                "{}",
                serde_json::json!({ "tag": "uplink_events", "events": *events.lock().expect("lock") })
            );
        }
        _ => {
            eprintln!("usage: capture_probe list | level [DEVICE_ID] [SECONDS] | uplink WS_URL SESSION_ID DEVICE_ID|default SECONDS");
            std::process::exit(2);
        }
    }
    Ok(())
}
