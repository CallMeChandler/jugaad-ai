//! Capture engine: level test and session capture state machine.
//!
//! idle ──start_level_test──▶ testing ──stop_level_test──▶ idle
//! idle ──start_capture────▶ capturing ⇄ paused ──stop_capture──▶ idle
//!
//! Pause stops the cpal stream (device released); resume reopens it and marks the
//! next frame as a discontinuity. Every state change is emitted to the UI so the
//! capture indicator always reflects the real device state.

use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::mpsc::{self as std_mpsc, Receiver};
use std::sync::Arc;
use std::thread::JoinHandle;
use std::time::Instant;

use serde::Serialize;
use tokio::sync::mpsc::{self, error::TrySendError};

use crate::audio::{self, InputCallbacks, InputHandle, SystemAudioMethod};
use crate::dsp::{Framer, MonoResampler, PcmFrame, FRAME_SAMPLES};
use crate::error::{NativeError, NativeResult};
use crate::frame::{self, Source, SAMPLE_RATE};

/// Callback chunks buffered between the audio thread and the processor (~1–2 s).
const CHUNK_QUEUE: usize = 128;
/// Encoded frames buffered for the uplink: 50 × 100 ms = 5 s.
pub const FRAME_QUEUE: usize = 50;
/// Frames discarded after every stream open. Measured on the Linux dev host
/// (ALC236 via PipeWire): the first 100–200 ms after opening contained a
/// full-scale transient followed by digital silence. Not sent, not metered,
/// not shown on the meter; timestamps still advance so the clock stays aligned.
pub const WARMUP_FRAMES: u32 = 3;

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct CaptureStatus {
    pub state: &'static str,
    pub source: Option<&'static str>,
    pub device: Option<String>,
    pub level_dbfs: Option<f32>,
    pub frames_sent: u64,
    pub frames_dropped: u64,
    pub error: Option<String>,
}

impl CaptureStatus {
    pub fn idle(error: Option<String>) -> Self {
        Self {
            state: if error.is_some() { "error" } else { "idle" },
            source: None,
            device: None,
            level_dbfs: None,
            frames_sent: 0,
            frames_dropped: 0,
            error,
        }
    }
}

pub trait StatusSink: Send + Sync + 'static {
    fn emit(&self, status: &CaptureStatus);
}

pub struct Counters {
    pub seq: AtomicU32,
    pub sent: AtomicU64,
    /// Frames dropped because the uplink queue was full.
    pub dropped: AtomicU64,
    /// Device callback chunks dropped because the processor fell behind.
    pub overflow: Arc<AtomicU64>,
    pub discontinuity: AtomicBool,
    /// Latest peak level as f32 bits.
    pub level_bits: AtomicU32,
}

impl Counters {
    /// `None` until the first post-warm-up frame has been measured.
    fn level(&self) -> Option<f32> {
        let v = f32::from_bits(self.level_bits.load(Ordering::Relaxed));
        (!v.is_nan()).then_some(v)
    }
}

impl Default for Counters {
    fn default() -> Self {
        Self {
            seq: AtomicU32::new(0),
            sent: AtomicU64::new(0),
            dropped: AtomicU64::new(0),
            overflow: Arc::new(AtomicU64::new(0)),
            discontinuity: AtomicBool::new(false),
            // NaN = "no measurement yet" (0 bits would read as 0 dBFS, i.e. full scale).
            level_bits: AtomicU32::new(f32::NAN.to_bits()),
        }
    }
}

/// Where processed frames go.
pub struct FrameOut {
    pub source: Source,
    pub tx: mpsc::Sender<Vec<u8>>,
    /// Session clock origin; frame timestamps are relative to it.
    pub clock: Instant,
}

/// Static parts of the status, plus a way to emit it from the processor thread.
#[derive(Clone)]
pub struct StatusCtx {
    pub sink: Arc<dyn StatusSink>,
    pub state: &'static str,
    pub source: Option<&'static str>,
    pub device: String,
}

impl StatusCtx {
    pub fn snapshot(&self, c: &Counters) -> CaptureStatus {
        CaptureStatus {
            state: self.state,
            source: self.source,
            device: Some(self.device.clone()),
            level_dbfs: c.level(),
            frames_sent: c.sent.load(Ordering::Relaxed),
            frames_dropped: c.dropped.load(Ordering::Relaxed) + c.overflow.load(Ordering::Relaxed),
            error: None,
        }
    }
}

/// Resample + frame + (optionally) encode and queue. Runs until the chunk sender
/// is dropped (which happens when the cpal stream is dropped).
pub fn spawn_processor(
    rx: Receiver<Vec<f32>>,
    input_rate: u32,
    out: Option<FrameOut>,
    counters: Arc<Counters>,
    status: StatusCtx,
    warmup_frames: u32,
) -> NativeResult<JoinHandle<()>> {
    let mut resampler = MonoResampler::new(input_rate).map_err(NativeError::Device)?;
    std::thread::Builder::new()
        .name("jugaad-audio-dsp".into())
        .spawn(move || {
            let mut framer = Framer::default();
            let mut resampled = Vec::with_capacity(SAMPLE_RATE as usize / 10);
            let mut frames: Vec<PcmFrame> = Vec::new();
            let base_us = out
                .as_ref()
                .map_or(0, |o| o.clock.elapsed().as_micros() as u64);
            let mut emitted: u64 = 0;
            let mut seen_overflow = counters.overflow.load(Ordering::Relaxed);
            let mut uplink_open = true;
            let mut warmup = warmup_frames;
            for chunk in rx.iter() {
                resampled.clear();
                if let Err(e) = resampler.process(&chunk, &mut resampled) {
                    tracing::error!(error = %e, "resampler failed");
                    break;
                }
                frames.clear();
                framer.push(&resampled, &mut frames);
                for f in frames.drain(..) {
                    let ts_us = base_us + emitted * 1_000_000 / u64::from(SAMPLE_RATE);
                    emitted += FRAME_SAMPLES as u64;
                    if warmup > 0 {
                        warmup -= 1;
                        continue;
                    }
                    counters
                        .level_bits
                        .store(f.level.peak_dbfs.to_bits(), Ordering::Relaxed);
                    if let (Some(o), true) = (out.as_ref(), uplink_open) {
                        let overflow_now = counters.overflow.load(Ordering::Relaxed);
                        let gap = overflow_now != seen_overflow;
                        seen_overflow = overflow_now;
                        let disc = counters.discontinuity.swap(false, Ordering::Relaxed) || gap;
                        let seq = counters.seq.fetch_add(1, Ordering::Relaxed);
                        let bytes = frame::samples_to_le_bytes(&f.samples);
                        match frame::encode(o.source, seq, ts_us, disc, &bytes) {
                            Ok(encoded) => match o.tx.try_send(encoded) {
                                Ok(()) => {
                                    counters.sent.fetch_add(1, Ordering::Relaxed);
                                }
                                Err(TrySendError::Full(_)) => {
                                    // Drop newest, flag the gap so the server can mark it.
                                    counters.dropped.fetch_add(1, Ordering::Relaxed);
                                    counters.discontinuity.store(true, Ordering::Relaxed);
                                }
                                Err(TrySendError::Closed(_)) => uplink_open = false,
                            },
                            Err(e) => tracing::error!(error = %e, "frame encode failed"),
                        }
                    }
                    status.sink.emit(&status.snapshot(&counters));
                }
            }
        })
        .map_err(|e| NativeError::Internal(format!("spawn dsp thread: {e}")))
}

struct Running {
    input: InputHandle,
    processor: JoinHandle<()>,
}

impl Running {
    /// Stop the device first (drops the chunk sender), then join the processor.
    fn stop(self) {
        self.input.stop();
        if self.processor.join().is_err() {
            tracing::error!("dsp thread panicked");
        }
    }
}

fn start_running(
    device_id: Option<String>,
    allow_loopback: bool,
    out: Option<FrameOut>,
    counters: Arc<Counters>,
    sink: Arc<dyn StatusSink>,
    state: &'static str,
    source: Option<&'static str>,
) -> NativeResult<(Running, StatusCtx)> {
    let (tx, rx) = std_mpsc::sync_channel::<Vec<f32>>(CHUNK_QUEUE);
    let err_sink = sink.clone();
    let input = audio::open_input(
        device_id,
        allow_loopback,
        InputCallbacks {
            chunks: tx,
            overflow: counters.overflow.clone(),
            on_error: Box::new(move |e| {
                tracing::warn!(error = %e, "audio stream error");
                err_sink.emit(&CaptureStatus::idle(Some(format!(
                    "audio stream error: {e}"
                ))));
            }),
        },
    )?;
    let ctx = StatusCtx {
        sink,
        state,
        source,
        device: input.device_name.clone(),
    };
    let processor = match spawn_processor(
        rx,
        input.spec.sample_rate,
        out,
        counters,
        ctx.clone(),
        WARMUP_FRAMES,
    ) {
        Ok(p) => p,
        Err(e) => {
            input.stop();
            return Err(e);
        }
    };
    Ok((Running { input, processor }, ctx))
}

struct Capture {
    generation: u64,
    source: Source,
    device_id: Option<String>,
    running: Option<Running>,
    tx: mpsc::Sender<Vec<u8>>,
    counters: Arc<Counters>,
    clock: Instant,
    ctx: Option<StatusCtx>,
}

enum Mode {
    Idle,
    Testing(Running, Arc<Counters>),
    Capturing(Capture),
}

pub struct Engine {
    sink: Arc<dyn StatusSink>,
    mode: Mode,
    generation: u64,
    last: CaptureStatus,
}

/// System audio is captured only from an output monitor the user chose
/// explicitly — never a default, never a microphone.
pub fn validate_source_device(source: Source, device_id: Option<&str>) -> NativeResult<()> {
    match source {
        Source::Mic => Ok(()),
        Source::System if audio::system_audio_method() == SystemAudioMethod::Unavailable => {
            Err(NativeError::Unsupported(
                "System-audio capture is not available on this operating system.".into(),
            ))
        }
        Source::System => match device_id {
            Some(id) if audio::is_system_device_id(id) => Ok(()),
            Some(_) => Err(NativeError::InvalidArgument(
                "system audio must use an output's monitor or loopback device".into(),
            )),
            None => Err(NativeError::InvalidArgument(
                "choose which output's sound to capture first".into(),
            )),
        },
    }
}

pub fn source_label(s: Source) -> &'static str {
    match s {
        Source::Mic => "mic",
        Source::System => "system",
    }
}

impl Engine {
    pub fn new(sink: Arc<dyn StatusSink>) -> Self {
        Self {
            sink,
            mode: Mode::Idle,
            generation: 0,
            last: CaptureStatus::idle(None),
        }
    }

    fn publish(&mut self, status: CaptureStatus) {
        self.sink.emit(&status);
        self.last = status;
    }

    pub fn status(&self) -> CaptureStatus {
        match &self.mode {
            Mode::Idle => self.last.clone(),
            Mode::Testing(_, c) => CaptureStatus {
                level_dbfs: c.level(),
                ..self.last.clone()
            },
            Mode::Capturing(cap) => match &cap.ctx {
                Some(ctx) => ctx.snapshot(&cap.counters),
                None => self.last.clone(),
            },
        }
    }

    pub fn start_level_test(
        &mut self,
        source: Source,
        device_id: Option<String>,
    ) -> NativeResult<()> {
        validate_source_device(source, device_id.as_deref())?;
        if !matches!(self.mode, Mode::Idle) {
            return Err(NativeError::Busy);
        }
        let counters = Arc::new(Counters::default());
        let (running, ctx) = start_running(
            device_id,
            source == Source::System,
            None,
            counters.clone(),
            self.sink.clone(),
            "testing",
            None,
        )?;
        self.mode = Mode::Testing(running, counters.clone());
        let st = ctx.snapshot(&counters);
        self.publish(st);
        Ok(())
    }

    pub fn stop_level_test(&mut self) -> NativeResult<()> {
        match std::mem::replace(&mut self.mode, Mode::Idle) {
            Mode::Testing(running, _) => {
                running.stop();
                self.publish(CaptureStatus::idle(None));
                Ok(())
            }
            other => {
                self.mode = other;
                Ok(())
            }
        }
    }

    /// Begin capture with an already-authenticated uplink queue `tx`.
    /// Returns the generation id used to match late uplink events.
    pub fn begin_capture(
        &mut self,
        source: Source,
        device_id: Option<String>,
        tx: mpsc::Sender<Vec<u8>>,
    ) -> NativeResult<u64> {
        validate_source_device(source, device_id.as_deref())?;
        if let Mode::Testing(..) = self.mode {
            self.stop_level_test()?;
        }
        if !matches!(self.mode, Mode::Idle) {
            return Err(NativeError::Busy);
        }
        self.generation += 1;
        let counters = Arc::new(Counters::default());
        let clock = Instant::now();
        let out = FrameOut {
            source,
            tx: tx.clone(),
            clock,
        };
        let (running, ctx) = start_running(
            device_id.clone(),
            source == Source::System,
            Some(out),
            counters.clone(),
            self.sink.clone(),
            "capturing",
            Some(source_label(source)),
        )?;
        let st = ctx.snapshot(&counters);
        self.mode = Mode::Capturing(Capture {
            generation: self.generation,
            source,
            device_id,
            running: Some(running),
            tx,
            counters,
            clock,
            ctx: Some(ctx),
        });
        self.publish(st);
        Ok(self.generation)
    }

    pub fn pause(&mut self) -> NativeResult<()> {
        let Mode::Capturing(cap) = &mut self.mode else {
            return Err(NativeError::NotRunning);
        };
        if let Some(r) = cap.running.take() {
            r.stop(); // device released here
            cap.counters.discontinuity.store(true, Ordering::Relaxed);
        }
        let mut st = cap
            .ctx
            .as_ref()
            .map_or_else(|| CaptureStatus::idle(None), |c| c.snapshot(&cap.counters));
        st.state = "paused";
        st.level_dbfs = None;
        if let Some(ctx) = cap.ctx.as_mut() {
            ctx.state = "paused";
        }
        self.publish(st);
        Ok(())
    }

    pub fn resume(&mut self) -> NativeResult<()> {
        let sink = self.sink.clone();
        let Mode::Capturing(cap) = &mut self.mode else {
            return Err(NativeError::NotRunning);
        };
        if cap.running.is_some() {
            return Ok(());
        }
        let out = FrameOut {
            source: cap.source,
            tx: cap.tx.clone(),
            clock: cap.clock,
        };
        let (running, ctx) = start_running(
            cap.device_id.clone(),
            cap.source == Source::System,
            Some(out),
            cap.counters.clone(),
            sink,
            "capturing",
            Some(source_label(cap.source)),
        )?;
        cap.running = Some(running);
        let st = ctx.snapshot(&cap.counters);
        cap.ctx = Some(ctx);
        self.publish(st);
        Ok(())
    }

    /// Stop everything and release the device. Idempotent.
    pub fn stop(&mut self, error: Option<String>) {
        match std::mem::replace(&mut self.mode, Mode::Idle) {
            Mode::Idle => {}
            Mode::Testing(r, _) => r.stop(),
            Mode::Capturing(mut cap) => {
                if let Some(r) = cap.running.take() {
                    r.stop();
                }
                // Dropping `cap` drops the last frame sender → uplink closes cleanly.
            }
        }
        self.publish(CaptureStatus::idle(error));
    }

    /// Called when the uplink dies on its own; ignored if a newer capture started.
    pub fn uplink_lost(&mut self, generation: u64, reason: String) {
        if let Mode::Capturing(cap) = &self.mode {
            if cap.generation == generation {
                self.stop(Some(format!(
                    "Audio uplink closed: {reason}. Capture stopped."
                )));
            }
        }
    }

    pub fn report_server_error(&mut self, generation: u64, code: &str, message: &str) {
        if let Mode::Capturing(cap) = &self.mode {
            if cap.generation == generation {
                let mut st = self.status();
                st.error = Some(format!("{code}: {message}"));
                self.publish(st);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Mutex;

    #[derive(Default)]
    struct Collect(Mutex<Vec<CaptureStatus>>);
    impl StatusSink for Collect {
        fn emit(&self, s: &CaptureStatus) {
            self.0.lock().expect("lock").push(s.clone());
        }
    }

    fn ctx(sink: Arc<Collect>) -> StatusCtx {
        StatusCtx {
            sink,
            state: "capturing",
            source: Some("mic"),
            device: "synthetic".into(),
        }
    }

    fn header(f: &[u8]) -> (u32, u64, u8, usize) {
        let seq = u32::from_le_bytes(f[8..12].try_into().expect("seq"));
        let ts = u64::from_le_bytes(f[12..20].try_into().expect("ts"));
        let len = u32::from_le_bytes(f[20..24].try_into().expect("len")) as usize;
        (seq, ts, f[5], len)
    }

    #[test]
    fn synthetic_48k_stream_becomes_sequenced_100ms_frames() {
        let sink = Arc::new(Collect::default());
        let counters = Arc::new(Counters::default());
        let (chunk_tx, chunk_rx) = std_mpsc::sync_channel(CHUNK_QUEUE);
        let (tx, mut rx) = mpsc::channel(FRAME_QUEUE);
        let p = spawn_processor(
            chunk_rx,
            48_000,
            Some(FrameOut {
                source: Source::Mic,
                tx,
                clock: Instant::now(),
            }),
            counters.clone(),
            ctx(sink.clone()),
            0,
        )
        .expect("processor");
        // 1 s of 48 kHz audio in 480-sample callbacks (10 ms each).
        for i in 0..100 {
            let chunk: Vec<f32> = (0..480)
                .map(|n| {
                    0.3 * ((i * 480 + n) as f32 * 440.0 * std::f32::consts::TAU / 48_000.0).sin()
                })
                .collect();
            chunk_tx.send(chunk).expect("send");
        }
        drop(chunk_tx);
        p.join().expect("join");
        let mut frames = Vec::new();
        while let Ok(f) = rx.try_recv() {
            frames.push(f);
        }
        // ~1 s minus resampler latency → 9 full 100 ms frames.
        assert_eq!(frames.len(), 9, "frames");
        for (i, f) in frames.iter().enumerate() {
            let (seq, ts, flags, len) = header(f);
            assert_eq!(seq as usize, i);
            assert_eq!(len, FRAME_SAMPLES * 2);
            assert_eq!(flags, 0, "no discontinuity in a clean stream");
            if i > 0 {
                assert_eq!(ts - header(&frames[i - 1]).1, 100_000, "100 ms spacing");
            }
        }
        assert_eq!(counters.sent.load(Ordering::Relaxed), 9);
        let statuses = sink.0.lock().expect("lock");
        assert_eq!(statuses.len(), 9);
        let lvl = statuses.last().and_then(|s| s.level_dbfs).expect("level");
        assert!((lvl - 20.0 * 0.3f32.log10()).abs() < 1.5, "peak {lvl}");
    }

    #[test]
    fn full_uplink_queue_drops_and_flags_discontinuity() {
        let sink = Arc::new(Collect::default());
        let counters = Arc::new(Counters::default());
        let (chunk_tx, chunk_rx) = std_mpsc::sync_channel(CHUNK_QUEUE);
        let (tx, mut rx) = mpsc::channel(2);
        let p = spawn_processor(
            chunk_rx,
            16_000,
            Some(FrameOut {
                source: Source::Mic,
                tx,
                clock: Instant::now(),
            }),
            counters.clone(),
            ctx(sink),
            0,
        )
        .expect("processor");
        for _ in 0..4 {
            chunk_tx.send(vec![0.1; FRAME_SAMPLES]).expect("send");
        }
        // Make room, then one more frame: it must carry the discontinuity flag.
        std::thread::sleep(std::time::Duration::from_millis(100));
        let a = rx.try_recv().expect("frame 0");
        let b = rx.try_recv().expect("frame 1");
        chunk_tx.send(vec![0.1; FRAME_SAMPLES]).expect("send");
        drop(chunk_tx);
        p.join().expect("join");
        let c = rx.try_recv().expect("frame after gap");
        assert_eq!(header(&a).2, 0);
        assert_eq!(header(&b).2, 0);
        let (seq, _, flags, _) = header(&c);
        assert_eq!(flags & frame::FLAG_DISCONTINUITY, 1, "gap flagged");
        assert_eq!(seq, 4, "dropped frames still consume sequence numbers");
        assert_eq!(counters.dropped.load(Ordering::Relaxed), 2);
    }

    #[test]
    fn device_overflow_marks_next_frame() {
        let sink = Arc::new(Collect::default());
        let counters = Arc::new(Counters::default());
        let (chunk_tx, chunk_rx) = std_mpsc::sync_channel(CHUNK_QUEUE);
        let (tx, mut rx) = mpsc::channel(FRAME_QUEUE);
        let p = spawn_processor(
            chunk_rx,
            16_000,
            Some(FrameOut {
                source: Source::Mic,
                tx,
                clock: Instant::now(),
            }),
            counters.clone(),
            ctx(sink),
            0,
        )
        .expect("processor");
        chunk_tx.send(vec![0.0; FRAME_SAMPLES]).expect("send");
        std::thread::sleep(std::time::Duration::from_millis(50));
        counters.overflow.fetch_add(3, Ordering::Relaxed); // simulated callback drops
        chunk_tx.send(vec![0.0; FRAME_SAMPLES]).expect("send");
        drop(chunk_tx);
        p.join().expect("join");
        assert_eq!(header(&rx.try_recv().expect("f0")).2, 0);
        assert_eq!(header(&rx.try_recv().expect("f1")).2, 1);
    }

    #[test]
    fn warmup_frames_are_discarded_but_keep_the_clock() {
        let sink = Arc::new(Collect::default());
        let counters = Arc::new(Counters::default());
        let (chunk_tx, chunk_rx) = std_mpsc::sync_channel(CHUNK_QUEUE);
        let (tx, mut rx) = mpsc::channel(FRAME_QUEUE);
        let p = spawn_processor(
            chunk_rx,
            16_000,
            Some(FrameOut {
                source: Source::Mic,
                tx,
                clock: Instant::now(),
            }),
            counters.clone(),
            ctx(sink.clone()),
            WARMUP_FRAMES,
        )
        .expect("processor");
        // Full-scale "pop" in the warm-up window, then quiet audio.
        chunk_tx.send(vec![1.0; FRAME_SAMPLES]).expect("send");
        chunk_tx.send(vec![0.0; FRAME_SAMPLES * 2]).expect("send");
        chunk_tx.send(vec![0.01; FRAME_SAMPLES * 2]).expect("send");
        drop(chunk_tx);
        p.join().expect("join");
        let first = rx.try_recv().expect("first frame after warm-up");
        let (seq, ts, _, _) = header(&first);
        assert_eq!(seq, 0, "warm-up frames do not consume sequence numbers");
        assert!(ts >= 300_000, "timestamp reflects discarded warm-up: {ts}");
        assert!(rx.try_recv().is_ok());
        assert!(rx.try_recv().is_err(), "exactly two frames sent");
        let peak = sink
            .0
            .lock()
            .expect("lock")
            .iter()
            .filter_map(|s| s.level_dbfs)
            .fold(-200.0f32, f32::max);
        assert!(peak < -30.0, "pop never reached the meter: {peak}");
    }

    #[test]
    fn system_audio_requires_an_explicit_monitor_device() {
        assert!(validate_source_device(Source::Mic, None).is_ok());
        assert!(validate_source_device(Source::System, Some("alsa:default")).is_err());
        assert!(validate_source_device(Source::System, Some("pulseaudio:mic_source")).is_err());
        assert!(validate_source_device(Source::System, Some("garbage")).is_err());
        let none = validate_source_device(Source::System, None);
        match audio::system_audio_method() {
            SystemAudioMethod::MonitorSource => {
                assert!(matches!(none, Err(NativeError::InvalidArgument(_))));
                assert!(validate_source_device(
                    Source::System,
                    Some("pulseaudio:alsa_output.pci.analog-stereo.monitor")
                )
                .is_ok());
            }
            SystemAudioMethod::OutputLoopback => {
                assert!(matches!(none, Err(NativeError::InvalidArgument(_))));
            }
            SystemAudioMethod::Unavailable => {
                assert!(matches!(none, Err(NativeError::Unsupported(_))));
            }
        }
        assert_eq!(audio::monitor_name_for_sink("sink_a"), "sink_a.monitor");
    }

    #[test]
    fn loopback_only_for_system_audio_on_output_only_devices() {
        // A device with an input stream is always opened as an input.
        assert!(!audio::use_loopback(true, true, true).unwrap());
        assert!(!audio::use_loopback(false, true, false).unwrap());
        // A microphone selection never silently becomes loopback.
        assert!(matches!(
            audio::use_loopback(false, false, true),
            Err(NativeError::InvalidArgument(_))
        ));
        assert!(matches!(
            audio::use_loopback(true, false, false),
            Err(NativeError::Device(_))
        ));
        let sys = audio::use_loopback(true, false, true);
        if audio::system_audio_method() == SystemAudioMethod::OutputLoopback {
            assert!(sys.unwrap());
        } else {
            assert!(matches!(sys, Err(NativeError::Unsupported(_))));
        }
    }

    #[test]
    fn system_audio_method_matches_the_target_os() {
        let m = audio::system_audio_method();
        if cfg!(target_os = "linux") {
            assert_eq!(m, SystemAudioMethod::MonitorSource);
        } else if cfg!(any(target_os = "windows", target_os = "macos")) {
            assert_eq!(m, SystemAudioMethod::OutputLoopback);
        } else {
            assert_eq!(m, SystemAudioMethod::Unavailable);
        }
    }

    #[test]
    fn engine_refuses_system_audio_without_monitor_and_controls_without_capture() {
        let sink: Arc<dyn StatusSink> = Arc::new(Collect::default());
        let mut e = Engine::new(sink);
        let (tx, _rx) = mpsc::channel(1);
        assert!(e.begin_capture(Source::System, None, tx).is_err());
        assert_eq!(e.status().state, "idle", "nothing opened");
        assert!(matches!(e.pause(), Err(NativeError::NotRunning)));
        assert_eq!(
            Counters::default().level(),
            None,
            "no fake full-scale level before audio"
        );
        assert!(matches!(e.resume(), Err(NativeError::NotRunning)));
        e.stop(None);
        assert_eq!(e.status().state, "idle");
    }
}
