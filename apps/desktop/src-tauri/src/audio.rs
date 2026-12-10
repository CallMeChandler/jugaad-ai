//! cpal device access. Each open input lives on its own thread that owns the
//! `cpal::Stream`; stopping the handle drops the stream on that thread, which
//! releases the device (PipeWire/ALSA client disappears).

use std::str::FromStr;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{self, SyncSender, TrySendError};
use std::sync::Arc;
use std::thread::JoinHandle;
use std::time::Duration;

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{FromSample, SampleFormat, SizedSample};
use serde::Serialize;

use crate::dsp::downmix_into;
use crate::error::{NativeError, NativeResult};

#[derive(Debug, Clone, Serialize)]
pub struct DeviceInfo {
    pub id: String,
    pub name: String,
    pub is_default: bool,
    /// "input" for microphones; "monitor" for an output's monitor source (Linux);
    /// "loopback" for an output device captured through loopback (Windows, macOS).
    pub kind: &'static str,
}

/// How "system audio" (sound playing on an output the user chose) is captured.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum SystemAudioMethod {
    /// Linux: the PulseAudio/PipeWire monitor source of an output.
    MonitorSource,
    /// Windows (WASAPI loopback) and macOS 14.6+ (Core Audio process tap, created by
    /// cpal): an input stream opened on an output device.
    OutputLoopback,
    Unavailable,
}

pub const fn system_audio_method() -> SystemAudioMethod {
    if cfg!(target_os = "linux") {
        SystemAudioMethod::MonitorSource
    } else if cfg!(any(target_os = "windows", target_os = "macos")) {
        SystemAudioMethod::OutputLoopback
    } else {
        SystemAudioMethod::Unavailable
    }
}

/// Outputs on `host` offered for loopback capture. Compiled on every OS so the
/// Linux build type-checks it; only called where cpal implements output loopback.
pub fn list_loopback_outputs(host: &cpal::Host) -> NativeResult<Vec<DeviceInfo>> {
    let default_id = host.default_output_device().and_then(|d| d.id().ok());
    let mut out = Vec::new();
    for d in host.output_devices()? {
        let Ok(id) = d.id() else { continue };
        out.push(DeviceInfo {
            is_default: default_id.as_ref() == Some(&id),
            id: id.to_string(),
            name: format!("Sound playing on: {}", device_name(&d)),
            kind: "loopback",
        });
    }
    Ok(out)
}

/// Every output whose sound can be captured on this OS. The user picks one
/// explicitly; nothing is captured until an authorized-live session starts with
/// system-audio consent (or the user runs a level test in Settings).
pub fn list_system_sources() -> NativeResult<Vec<DeviceInfo>> {
    match system_audio_method() {
        SystemAudioMethod::MonitorSource => list_monitor_sources(),
        SystemAudioMethod::OutputLoopback => list_loopback_outputs(&cpal::default_host()),
        SystemAudioMethod::Unavailable => Err(NativeError::Unsupported(
            "System-audio capture is not available on this operating system.".into(),
        )),
    }
}

/// Whether `device_id` can name a system-audio source on this OS. Loopback ids are
/// additionally checked to be output devices when opened.
pub fn is_system_device_id(device_id: &str) -> bool {
    match system_audio_method() {
        SystemAudioMethod::MonitorSource => is_monitor_id(device_id),
        SystemAudioMethod::OutputLoopback => cpal::DeviceId::from_str(device_id)
            .map(|id| id.host() == cpal::default_host().id())
            .unwrap_or(false),
        SystemAudioMethod::Unavailable => false,
    }
}

/// Whether an opened device should be captured as output loopback. Only system
/// audio may do this: a microphone selection never silently becomes loopback.
pub fn use_loopback(
    allow_loopback: bool,
    supports_input: bool,
    supports_output: bool,
) -> NativeResult<bool> {
    if supports_input {
        return Ok(false);
    }
    if !supports_output {
        return Err(NativeError::Device(
            "the selected device has no audio stream".into(),
        ));
    }
    if !allow_loopback {
        return Err(NativeError::InvalidArgument(
            "an output device cannot be used as a microphone".into(),
        ));
    }
    if system_audio_method() != SystemAudioMethod::OutputLoopback {
        return Err(NativeError::Unsupported(
            "output loopback capture is not available on this operating system".into(),
        ));
    }
    Ok(true)
}

fn device_name(d: &cpal::Device) -> String {
    d.description()
        .map(|desc| desc.name().to_owned())
        .unwrap_or_else(|_| d.to_string())
}

/// Host used for microphones. On Linux this stays ALSA (the M3 behaviour, which
/// PipeWire/PulseAudio serve through their ALSA plugins); enabling cpal's
/// PulseAudio host for system audio must not silently change the mic path.
fn mic_host() -> cpal::Host {
    #[cfg(target_os = "linux")]
    {
        if let Ok(host) = cpal::host_from_id(cpal::HostId::Alsa) {
            return host;
        }
    }
    cpal::default_host()
}

pub fn list_input_devices() -> NativeResult<Vec<DeviceInfo>> {
    let host = mic_host();
    let default_id = host.default_input_device().and_then(|d| d.id().ok());
    let mut out = Vec::new();
    for d in host.input_devices()? {
        let Ok(id) = d.id() else { continue };
        // ALSA's "null" PCM only ever yields zeros; offering it as a mic is misleading.
        if id.id() == "null" {
            continue;
        }
        out.push(DeviceInfo {
            is_default: default_id.as_ref() == Some(&id),
            id: id.to_string(),
            name: device_name(&d),
            kind: "input",
        });
    }
    Ok(out)
}

/// PulseAudio names an output's monitor source `<sink name>.monitor`.
pub fn monitor_name_for_sink(sink: &str) -> String {
    format!("{sink}.monitor")
}

/// A system-audio device id must name a PulseAudio monitor source; anything else
/// (a microphone, a raw ALSA device) is refused for `source = system`.
pub fn is_monitor_id(device_id: &str) -> bool {
    match cpal::DeviceId::from_str(device_id) {
        #[cfg(target_os = "linux")]
        Ok(id) => id.host() == cpal::HostId::PulseAudio && id.id().ends_with(".monitor"),
        #[cfg(not(target_os = "linux"))]
        Ok(_) => false,
        Err(_) => false,
    }
}

/// Outputs whose sound can be captured, as their monitor sources (Linux:
/// PulseAudio or PipeWire's pulse server). The user picks one explicitly; nothing
/// is captured until an authorized-live session starts with system-audio consent.
#[cfg(target_os = "linux")]
pub fn list_monitor_sources() -> NativeResult<Vec<DeviceInfo>> {
    let host = cpal::host_from_id(cpal::HostId::PulseAudio).map_err(|e| {
        NativeError::Unsupported(format!(
            "System audio needs a PulseAudio or PipeWire (pipewire-pulse) sound server: {e}"
        ))
    })?;
    let default_sink = host
        .default_output_device()
        .and_then(|d| d.id().ok())
        .map(|id| id.id().to_owned());
    let sources: Vec<(cpal::DeviceId, cpal::Device)> = host
        .input_devices()?
        .filter_map(|d| d.id().ok().map(|id| (id, d)))
        .collect();
    let mut out = Vec::new();
    for sink in host.output_devices()? {
        let Ok(sink_id) = sink.id() else { continue };
        let monitor = monitor_name_for_sink(sink_id.id());
        if !sources.iter().any(|(id, _)| id.id() == monitor) {
            continue;
        }
        out.push(DeviceInfo {
            id: cpal::DeviceId::new(cpal::HostId::PulseAudio, &monitor).to_string(),
            name: format!("Sound playing on: {}", device_name(&sink)),
            is_default: default_sink.as_deref() == Some(sink_id.id()),
            kind: "monitor",
        });
    }
    Ok(out)
}

#[cfg(not(target_os = "linux"))]
pub fn list_monitor_sources() -> NativeResult<Vec<DeviceInfo>> {
    Err(NativeError::Unsupported(
        "System-audio capture is only implemented on Linux so far.".into(),
    ))
}

fn find_device(device_id: Option<&str>) -> NativeResult<cpal::Device> {
    match device_id {
        None => mic_host()
            .default_input_device()
            .ok_or_else(|| NativeError::Device("no default input device".into())),
        Some(raw) => {
            let id = cpal::DeviceId::from_str(raw)
                .map_err(|e| NativeError::InvalidArgument(format!("bad device id: {e}")))?;
            let host = cpal::host_from_id(id.host())
                .map_err(|e| NativeError::Device(format!("audio host unavailable: {e}")))?;
            host.device_by_id(&id)
                .ok_or_else(|| NativeError::Device("selected input device is not available".into()))
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub struct InputSpec {
    pub sample_rate: u32,
    pub channels: u16,
}

/// Mono f32 chunks at `InputSpec::sample_rate`. Bounded: when the consumer falls
/// behind the callback drops the chunk and counts it (never blocks the audio thread).
pub type ChunkSender = SyncSender<Vec<f32>>;

pub struct InputHandle {
    stop_tx: Option<mpsc::Sender<()>>,
    thread: Option<JoinHandle<()>>,
    pub spec: InputSpec,
    pub device_name: String,
}

impl InputHandle {
    /// Stop and release the device. Blocks until the stream is dropped.
    pub fn stop(mut self) {
        self.shutdown();
    }

    fn shutdown(&mut self) {
        self.stop_tx.take();
        if let Some(t) = self.thread.take() {
            if t.join().is_err() {
                tracing::error!("audio input thread panicked during shutdown");
            }
        }
    }
}

impl Drop for InputHandle {
    fn drop(&mut self) {
        self.shutdown();
    }
}

pub struct InputCallbacks {
    pub chunks: ChunkSender,
    pub overflow: Arc<AtomicU64>,
    pub on_error: Box<dyn Fn(String) + Send + 'static>,
}

fn build_stream<T>(
    device: &cpal::Device,
    config: cpal::StreamConfig,
    cb: InputCallbacks,
) -> Result<cpal::Stream, cpal::Error>
where
    T: SizedSample + Send + 'static,
    f32: FromSample<T>,
{
    let channels = usize::from(config.channels);
    let InputCallbacks {
        chunks,
        overflow,
        on_error,
    } = cb;
    let mut scratch: Vec<f32> = Vec::new();
    device.build_input_stream::<T, _, _>(
        config,
        move |data: &[T], _info| {
            scratch.clear();
            scratch.extend(data.iter().map(|s| s.to_sample::<f32>()));
            let mut mono = Vec::with_capacity(scratch.len() / channels.max(1));
            downmix_into(&scratch, channels, &mut mono);
            match chunks.try_send(mono) {
                Ok(()) => {}
                Err(TrySendError::Full(_)) | Err(TrySendError::Disconnected(_)) => {
                    overflow.fetch_add(1, Ordering::Relaxed);
                }
            }
        },
        move |err| on_error(err.to_string()),
        None,
    )
}

/// Open an input device on a dedicated thread and start streaming.
///
/// `allow_loopback`: system audio only. On Windows/macOS an output device is then
/// opened in loopback mode with its output format (cpal enables WASAPI loopback or
/// creates a Core Audio process tap for an input stream on an output device).
pub fn open_input(
    device_id: Option<String>,
    allow_loopback: bool,
    cb: InputCallbacks,
) -> NativeResult<InputHandle> {
    let (ready_tx, ready_rx) = mpsc::sync_channel::<NativeResult<(InputSpec, String)>>(1);
    let (stop_tx, stop_rx) = mpsc::channel::<()>();
    let thread = std::thread::Builder::new()
        .name("jugaad-audio-input".into())
        .spawn(move || {
            let opened = (|| -> NativeResult<(cpal::Stream, InputSpec, String)> {
                let device = find_device(device_id.as_deref())?;
                let name = device_name(&device);
                let loopback = use_loopback(
                    allow_loopback,
                    device.supports_input(),
                    device.supports_output(),
                )?;
                let supported = if loopback {
                    tracing::info!("opening output device in loopback mode");
                    device.default_output_config()?
                } else {
                    device.default_input_config()?
                };
                let config = supported.config();
                let spec = InputSpec {
                    sample_rate: config.sample_rate,
                    channels: config.channels,
                };
                let stream = match supported.sample_format() {
                    SampleFormat::F32 => build_stream::<f32>(&device, config, cb)?,
                    SampleFormat::I16 => build_stream::<i16>(&device, config, cb)?,
                    SampleFormat::I32 => build_stream::<i32>(&device, config, cb)?,
                    SampleFormat::U16 => build_stream::<u16>(&device, config, cb)?,
                    SampleFormat::U8 => build_stream::<u8>(&device, config, cb)?,
                    SampleFormat::I8 => build_stream::<i8>(&device, config, cb)?,
                    SampleFormat::F64 => build_stream::<f64>(&device, config, cb)?,
                    other => {
                        return Err(NativeError::Unsupported(format!(
                            "unsupported device sample format {other:?}"
                        )))
                    }
                };
                stream.play()?;
                Ok((stream, spec, name))
            })();
            match opened {
                Ok((stream, spec, name)) => {
                    let _ = ready_tx.send(Ok((spec, name)));
                    // Block until stop() drops the sender (or the handle is dropped).
                    let _ = stop_rx.recv();
                    drop(stream);
                }
                Err(e) => {
                    let _ = ready_tx.send(Err(e));
                }
            }
        })
        .map_err(|e| NativeError::Internal(format!("spawn audio thread: {e}")))?;

    match ready_rx.recv_timeout(Duration::from_secs(5)) {
        Ok(Ok((spec, device_name))) => Ok(InputHandle {
            stop_tx: Some(stop_tx),
            thread: Some(thread),
            spec,
            device_name,
        }),
        Ok(Err(e)) => {
            let _ = thread.join();
            Err(e)
        }
        Err(_) => {
            drop(stop_tx);
            Err(NativeError::Device(
                "timed out opening the input device".into(),
            ))
        }
    }
}
