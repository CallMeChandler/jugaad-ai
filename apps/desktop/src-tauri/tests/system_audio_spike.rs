//! M6 Linux system-audio spike (opt-in, real sound server).
//!
//! Creates a private null sink `jugaad_spike`, plays a synthetic 440 Hz tone into
//! it, and captures that sink's monitor through Jugaad's own device code. It
//! never touches the user's real outputs: if loading the sink changes the default
//! output, the default is restored immediately and the test aborts. The module is
//! always unloaded afterwards.
//!
//! Run: `JUGAAD_SYSTEM_AUDIO_SPIKE=1 cargo test --test system_audio_spike -- --ignored --nocapture`
#![cfg(target_os = "linux")]

use std::process::Command;
use std::sync::atomic::AtomicU64;
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};

use jugaad_desktop_lib::audio::{list_monitor_sources, open_input, InputCallbacks};
use jugaad_desktop_lib::engine::{CaptureStatus, Engine, StatusSink};
use jugaad_desktop_lib::frame::Source;

struct Quiet;

impl StatusSink for Quiet {
    fn emit(&self, _status: &CaptureStatus) {}
}

fn play(tone: &std::path::Path) -> std::process::Child {
    Command::new("pacat")
        .args(["--playback", &format!("--device={SINK}")])
        .args(["--format=s16le", "--rate=48000", "--channels=1"])
        .arg(tone)
        .spawn()
        .expect("pacat")
}

const SINK: &str = "jugaad_spike";

fn pactl(args: &[&str]) -> Option<String> {
    let out = Command::new("pactl").args(args).output().ok()?;
    out.status
        .success()
        .then(|| String::from_utf8_lossy(&out.stdout).trim().to_string())
}

struct NullSink {
    module: String,
}

impl Drop for NullSink {
    fn drop(&mut self) {
        let _ = pactl(&["unload-module", &self.module]);
    }
}

fn tone_file() -> std::path::PathBuf {
    let rate = 48_000.0_f32;
    let mut pcm = Vec::with_capacity(48_000 * 3 * 2);
    for n in 0..(48_000 * 3) {
        let v = (2.0 * std::f32::consts::PI * 440.0 * n as f32 / rate).sin() * 0.5;
        pcm.extend_from_slice(&((v * i16::MAX as f32) as i16).to_le_bytes());
    }
    let path = std::env::temp_dir().join(format!("jugaad-tone-{}.raw", uuid::Uuid::new_v4()));
    std::fs::write(&path, pcm).unwrap();
    path
}

#[test]
#[ignore = "opt-in: needs a PulseAudio/PipeWire-pulse server; set JUGAAD_SYSTEM_AUDIO_SPIKE=1"]
fn captures_a_private_null_sink_monitor() {
    if std::env::var("JUGAAD_SYSTEM_AUDIO_SPIKE").as_deref() != Ok("1") {
        eprintln!("skipped: set JUGAAD_SYSTEM_AUDIO_SPIKE=1");
        return;
    }
    let default_before = pactl(&["get-default-sink"]).expect("pactl get-default-sink");
    let module = pactl(&[
        "load-module",
        "module-null-sink",
        &format!("sink_name={SINK}"),
        "sink_properties=device.description=JugaadSpike",
    ])
    .expect("load null sink");
    let _guard = NullSink { module };
    let default_after = pactl(&["get-default-sink"]).unwrap_or_default();
    if default_after != default_before {
        let _ = pactl(&["set-default-sink", &default_before]);
        panic!("loading the null sink changed the default output; restored it and aborted");
    }

    // 1. Listing offers the private sink's monitor (and only monitors).
    let monitors = list_monitor_sources().expect("list monitors");
    assert!(monitors.iter().all(|m| m.kind == "monitor"));
    let id = format!("pulseaudio:{SINK}.monitor");
    let entry = monitors
        .iter()
        .find(|m| m.id == id)
        .unwrap_or_else(|| panic!("{id} not listed: {monitors:?}"));
    eprintln!("listed: {} ({})", entry.name, entry.id);

    // 2. Capture the monitor while a tone plays into the null sink.
    let (tx, rx) = mpsc::sync_channel::<Vec<f32>>(512);
    let handle = open_input(
        Some(id.clone()),
        true,
        InputCallbacks {
            chunks: tx,
            overflow: Arc::new(AtomicU64::new(0)),
            on_error: Box::new(|e| eprintln!("stream error: {e}")),
        },
    )
    .expect("open monitor");
    eprintln!(
        "opened '{}' at {} Hz, {} ch",
        handle.device_name, handle.spec.sample_rate, handle.spec.channels
    );
    let tone = tone_file();
    let mut player = play(&tone);

    let deadline = Instant::now() + Duration::from_secs(3);
    let (mut samples, mut peak) = (0usize, 0.0_f32);
    while Instant::now() < deadline {
        if let Ok(chunk) = rx.recv_timeout(Duration::from_millis(200)) {
            samples += chunk.len();
            peak = chunk.iter().fold(peak, |m, s| m.max(s.abs()));
        }
    }
    let _ = player.kill();
    let _ = player.wait();
    handle.stop();
    eprintln!("captured {samples} mono samples, peak {peak:.3}");
    assert!(
        samples > 48_000,
        "expected > 1 s of audio, got {samples} samples"
    );
    assert!(
        peak > 0.2,
        "expected the 0.5-amplitude tone, peak was {peak}"
    );

    // 3. Full engine path: resampled 16 kHz frames tagged as system audio.
    let mut engine = Engine::new(Arc::new(Quiet));
    let (ftx, mut frx) = tokio::sync::mpsc::channel::<Vec<u8>>(64);
    engine
        .begin_capture(Source::System, Some(id), ftx)
        .expect("begin system capture");
    let mut player = play(&tone);
    let deadline = Instant::now() + Duration::from_secs(3);
    let (mut frames, mut frame_peak) = (Vec::new(), 0i16);
    while Instant::now() < deadline {
        while let Ok(f) = frx.try_recv() {
            frame_peak = f[24..]
                .as_chunks::<2>()
                .0
                .iter()
                .map(|b| i16::from_le_bytes(*b).saturating_abs())
                .fold(frame_peak, i16::max);
            frames.push(f);
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    engine.stop(None);
    let _ = player.kill();
    let _ = player.wait();
    let _ = std::fs::remove_file(&tone);
    eprintln!("engine produced {} frames, peak {frame_peak}", frames.len());
    assert!(frames.len() >= 10, "expected >= 1 s of 100 ms frames");
    assert!(
        frames.iter().all(|f| f[3] == Source::System as u8),
        "tagged as system"
    );
    assert!(
        frame_peak > 8_000,
        "tone survives resampling, peak {frame_peak}"
    );
    assert_eq!(engine.status().state, "idle");
}
