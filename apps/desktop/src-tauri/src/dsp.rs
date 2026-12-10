//! Pure signal processing: downmix → resample to 16 kHz → 100 ms s16 frames.
//! No I/O here so every step is unit-testable with synthetic signals.

use rubato::audioadapter_buffers::direct::InterleavedSlice;
use rubato::{Async, FixedAsync, Resampler, SincInterpolationParameters, WindowFunction};

use crate::frame::SAMPLE_RATE;

/// 100 ms at 16 kHz = 1600 samples = 3200 payload bytes.
pub const FRAME_SAMPLES: usize = 1600;
/// Floor reported for digital silence.
pub const SILENCE_DBFS: f32 = -100.0;

/// Average interleaved channels into mono, appending to `out`.
pub fn downmix_into(interleaved: &[f32], channels: usize, out: &mut Vec<f32>) {
    if channels <= 1 {
        out.extend_from_slice(interleaved);
        return;
    }
    let scale = 1.0 / channels as f32;
    out.extend(
        interleaved
            .chunks_exact(channels)
            .map(|f| f.iter().sum::<f32>() * scale),
    );
}

/// Streaming mono resampler to 16 kHz. Pass-through when the input is already 16 kHz.
pub struct MonoResampler {
    inner: Option<Async<f32>>,
    pending: Vec<f32>,
    out_buf: Vec<f32>,
}

impl MonoResampler {
    pub fn new(input_rate: u32) -> Result<Self, String> {
        if input_rate == 0 {
            return Err("input sample rate is zero".into());
        }
        if input_rate == SAMPLE_RATE {
            return Ok(Self {
                inner: None,
                pending: Vec::new(),
                out_buf: Vec::new(),
            });
        }
        // 10 ms input chunks keep latency low; a 128-tap windowed sinc gives a
        // proper anti-aliasing low-pass for 48 kHz → 16 kHz speech.
        let chunk = (input_rate as usize / 100).max(1);
        let params = SincInterpolationParameters::new(128, WindowFunction::BlackmanHarris2);
        let inner = Async::<f32>::new_sinc(
            f64::from(SAMPLE_RATE) / f64::from(input_rate),
            1.1,
            &params,
            chunk,
            1,
            FixedAsync::Input,
        )
        .map_err(|e| e.to_string())?;
        let out_buf = vec![0.0; inner.output_frames_max()];
        Ok(Self {
            inner: Some(inner),
            pending: Vec::with_capacity(chunk * 4),
            out_buf,
        })
    }

    /// Feed mono samples at the input rate; appends 16 kHz samples to `out`.
    pub fn process(&mut self, input: &[f32], out: &mut Vec<f32>) -> Result<(), String> {
        let Some(r) = self.inner.as_mut() else {
            out.extend_from_slice(input);
            return Ok(());
        };
        self.pending.extend_from_slice(input);
        let mut start = 0;
        loop {
            let need = r.input_frames_next();
            if self.pending.len() - start < need {
                break;
            }
            let inp = InterleavedSlice::new(&self.pending[start..start + need], 1, need)
                .map_err(|e| e.to_string())?;
            let cap = self.out_buf.len();
            let mut o =
                InterleavedSlice::new_mut(&mut self.out_buf, 1, cap).map_err(|e| e.to_string())?;
            let (read, written) = r
                .process_into_buffer(&inp, &mut o, None)
                .map_err(|e| e.to_string())?;
            out.extend_from_slice(&self.out_buf[..written]);
            start += read;
        }
        self.pending.drain(..start);
        Ok(())
    }

    /// Drop buffered input (used after a pause/resume so stale audio is not sent).
    pub fn reset(&mut self) {
        self.pending.clear();
        if let Some(r) = self.inner.as_mut() {
            r.reset();
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Level {
    pub peak_dbfs: f32,
    pub rms_dbfs: f32,
}

fn to_dbfs(x: f32) -> f32 {
    if x <= 1e-5 {
        SILENCE_DBFS
    } else {
        (20.0 * x.log10()).max(SILENCE_DBFS)
    }
}

pub fn level(samples: &[f32]) -> Level {
    if samples.is_empty() {
        return Level {
            peak_dbfs: SILENCE_DBFS,
            rms_dbfs: SILENCE_DBFS,
        };
    }
    let peak = samples.iter().fold(0.0f32, |m, s| m.max(s.abs()));
    let rms = (samples.iter().map(|s| s * s).sum::<f32>() / samples.len() as f32).sqrt();
    Level {
        peak_dbfs: to_dbfs(peak),
        rms_dbfs: to_dbfs(rms),
    }
}

pub fn f32_to_i16(s: f32) -> i16 {
    // Clamp first so NaN/overflow can never wrap; NaN maps to 0.
    let c = if s.is_nan() { 0.0 } else { s.clamp(-1.0, 1.0) };
    (c * 32767.0).round() as i16
}

/// Accumulates 16 kHz mono samples and yields whole 100 ms frames.
#[derive(Default)]
pub struct Framer {
    buf: Vec<f32>,
}

pub struct PcmFrame {
    pub samples: Vec<i16>,
    pub level: Level,
}

impl Framer {
    pub fn push(&mut self, samples: &[f32], out: &mut Vec<PcmFrame>) {
        self.buf.extend_from_slice(samples);
        let whole = self.buf.len() / FRAME_SAMPLES * FRAME_SAMPLES;
        for chunk in self.buf[..whole].as_chunks::<FRAME_SAMPLES>().0 {
            out.push(PcmFrame {
                samples: chunk.iter().copied().map(f32_to_i16).collect(),
                level: level(chunk),
            });
        }
        self.buf.drain(..whole);
    }

    pub fn reset(&mut self) {
        self.buf.clear();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::f32::consts::PI;

    fn sine(rate: u32, freq: f32, secs: f32, amp: f32) -> Vec<f32> {
        let n = (rate as f32 * secs) as usize;
        (0..n)
            .map(|i| amp * (2.0 * PI * freq * i as f32 / rate as f32).sin())
            .collect()
    }

    fn zero_crossings(x: &[f32]) -> usize {
        x.windows(2)
            .filter(|w| (w[0] < 0.0) != (w[1] < 0.0))
            .count()
    }

    #[test]
    fn downmix_averages_channels() {
        let mut out = Vec::new();
        downmix_into(&[1.0, 0.0, 0.5, 0.5, -1.0, 1.0], 2, &mut out);
        assert_eq!(out, vec![0.5, 0.5, 0.0]);
    }

    #[test]
    fn resample_48k_preserves_duration_and_pitch() {
        let input = sine(48_000, 440.0, 1.0, 0.5);
        let mut r = MonoResampler::new(48_000).expect("resampler");
        let mut out = Vec::new();
        // Feed in irregular callback-sized pieces like a real device would.
        for piece in input.chunks(733) {
            r.process(piece, &mut out).expect("process");
        }
        // 1 s in → ~1 s out (minus at most one 10 ms chunk still buffered).
        assert!((15_800..=16_000).contains(&out.len()), "len {}", out.len());
        // Skip filter warm-up, then 440 Hz ≈ 880 zero crossings per second.
        let steady = &out[1_600..out.len() - 160];
        let secs = steady.len() as f32 / 16_000.0;
        let hz = zero_crossings(steady) as f32 / 2.0 / secs;
        assert!((hz - 440.0).abs() < 5.0, "measured {hz} Hz");
        // Amplitude preserved within 1 dB.
        let lvl = level(steady);
        assert!(
            (lvl.peak_dbfs - 20.0 * 0.5f32.log10()).abs() < 1.0,
            "{lvl:?}"
        );
    }

    #[test]
    fn resample_attenuates_above_nyquist() {
        // A 12 kHz tone at 48 kHz cannot be represented at 16 kHz and must be filtered.
        let input = sine(48_000, 12_000.0, 0.5, 0.5);
        let mut r = MonoResampler::new(48_000).expect("resampler");
        let mut out = Vec::new();
        r.process(&input, &mut out).expect("process");
        let lvl = level(&out[800..]);
        assert!(lvl.rms_dbfs < -40.0, "aliased energy {lvl:?}");
    }

    #[test]
    fn passthrough_at_16k() {
        let mut r = MonoResampler::new(16_000).expect("resampler");
        let mut out = Vec::new();
        r.process(&[0.1, 0.2], &mut out).expect("process");
        assert_eq!(out, vec![0.1, 0.2]);
        assert!(MonoResampler::new(0).is_err());
    }

    #[test]
    fn framer_emits_whole_frames_only() {
        let mut f = Framer::default();
        let mut out = Vec::new();
        f.push(&vec![0.25; FRAME_SAMPLES + 100], &mut out);
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].samples.len(), FRAME_SAMPLES);
        assert_eq!(out[0].samples[0], 8192);
        f.push(&vec![0.0; FRAME_SAMPLES - 100], &mut out);
        assert_eq!(out.len(), 2);
        assert_eq!(out[1].samples[0], 8192, "carry-over kept order");
        assert_eq!(*out[1].samples.last().expect("sample"), 0);
    }

    #[test]
    fn conversion_clamps_and_handles_nan() {
        assert_eq!(f32_to_i16(2.0), i16::MAX);
        assert_eq!(f32_to_i16(-2.0), -i16::MAX);
        assert_eq!(f32_to_i16(f32::NAN), 0);
    }

    #[test]
    fn silence_level_floor() {
        assert_eq!(level(&[0.0; 10]).peak_dbfs, SILENCE_DBFS);
        assert!((level(&[1.0; 10]).rms_dbfs).abs() < 1e-4);
    }
}
