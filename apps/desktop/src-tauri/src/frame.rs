//! Binary audio frame v1 — must match `services/api/app/contracts/audio_frame.py`
//! and `packages/contracts/src/audioFrame.ts` (shared vectors in
//! `packages/contracts/fixtures/audio-frame-vectors.json`).
//!
//! Header (24 bytes, little endian): magic "JA", version u8 = 1, source u8
//! (0 mic, 1 system), format u8 (1 = s16le 16 kHz mono), flags u8 (bit0 =
//! discontinuity), reserved u16, sequence u32, timestamp_us u64, payload_len u32.

pub const HEADER_LEN: usize = 24;
pub const MAX_PAYLOAD: usize = 8192;
pub const SAMPLE_RATE: u32 = 16_000;
const MAGIC: &[u8; 2] = b"JA";
const VERSION: u8 = 1;
const FORMAT_S16LE_16K_MONO: u8 = 1;
pub const FLAG_DISCONTINUITY: u8 = 0b1;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Source {
    Mic = 0,
    System = 1,
}

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
pub enum FrameError {
    #[error("payload too large: {0} bytes")]
    TooLarge(usize),
    #[error("payload must contain whole 16-bit samples")]
    OddPayload,
}

/// Encode one frame. `pcm` is little-endian s16 mono at 16 kHz.
pub fn encode(
    source: Source,
    sequence: u32,
    timestamp_us: u64,
    discontinuity: bool,
    pcm: &[u8],
) -> Result<Vec<u8>, FrameError> {
    if pcm.len() > MAX_PAYLOAD {
        return Err(FrameError::TooLarge(pcm.len()));
    }
    if !pcm.len().is_multiple_of(2) {
        return Err(FrameError::OddPayload);
    }
    let mut out = Vec::with_capacity(HEADER_LEN + pcm.len());
    out.extend_from_slice(MAGIC);
    out.push(VERSION);
    out.push(source as u8);
    out.push(FORMAT_S16LE_16K_MONO);
    out.push(if discontinuity { FLAG_DISCONTINUITY } else { 0 });
    out.extend_from_slice(&0u16.to_le_bytes());
    out.extend_from_slice(&sequence.to_le_bytes());
    out.extend_from_slice(&timestamp_us.to_le_bytes());
    // Length is bounded by MAX_PAYLOAD above, so the cast cannot truncate.
    out.extend_from_slice(&(pcm.len() as u32).to_le_bytes());
    out.extend_from_slice(pcm);
    Ok(out)
}

/// Convert i16 samples to the little-endian payload bytes.
pub fn samples_to_le_bytes(samples: &[i16]) -> Vec<u8> {
    let mut out = Vec::with_capacity(samples.len() * 2);
    for s in samples {
        out.extend_from_slice(&s.to_le_bytes());
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde::Deserialize;

    #[derive(Deserialize)]
    struct Vectors {
        header_size: usize,
        valid: Vec<Valid>,
    }

    #[derive(Deserialize)]
    struct Valid {
        name: String,
        source: String,
        sequence: u32,
        timestamp_us: u64,
        flags: u8,
        payload_hex: String,
        frame_hex: String,
    }

    fn unhex(s: &str) -> Vec<u8> {
        (0..s.len())
            .step_by(2)
            .map(|i| u8::from_str_radix(&s[i..i + 2], 16).expect("hex fixture"))
            .collect()
    }

    #[test]
    fn matches_shared_vectors() {
        let raw = include_str!("../../../../packages/contracts/fixtures/audio-frame-vectors.json");
        let v: Vectors = serde_json::from_str(raw).expect("fixture parses");
        assert_eq!(v.header_size, HEADER_LEN);
        assert!(!v.valid.is_empty());
        for case in v.valid {
            let source = match case.source.as_str() {
                "mic" => Source::Mic,
                "system" => Source::System,
                other => panic!("unexpected source {other}"),
            };
            let got = encode(
                source,
                case.sequence,
                case.timestamp_us,
                case.flags & FLAG_DISCONTINUITY != 0,
                &unhex(&case.payload_hex),
            )
            .expect("encodes");
            assert_eq!(got, unhex(&case.frame_hex), "vector {}", case.name);
        }
    }

    #[test]
    fn rejects_oversize_and_odd_payloads() {
        assert_eq!(
            encode(Source::Mic, 0, 0, false, &vec![0; MAX_PAYLOAD + 2]),
            Err(FrameError::TooLarge(MAX_PAYLOAD + 2))
        );
        assert_eq!(
            encode(Source::Mic, 0, 0, false, &[0; 3]),
            Err(FrameError::OddPayload)
        );
    }

    #[test]
    fn little_endian_samples() {
        assert_eq!(
            samples_to_le_bytes(&[1, -1, i16::MIN]),
            vec![1, 0, 0xff, 0xff, 0, 0x80]
        );
    }
}
