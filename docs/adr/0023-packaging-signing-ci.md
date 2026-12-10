# ADR 0023 — Packaging on native CI runners, unsigned until a person provisions certificates

Status: accepted (2026-12-08)

## Context
M8 needs installers and a plan for signed builds. The agent may not purchase certificates, handle secrets, push, or publish. Cross-compiling from this Linux host failed:
- `x86_64-pc-windows-msvc`: `aws-lc-sys` (pulled in by rustls with aws-lc-rs, ADR 0012) reports that the GNU compiler is not supported for the target.
- `aarch64-apple-darwin`: `objc2-exception-helper` needs Apple's toolchain and SDK.

## Decision
- **Bundle configuration** in `tauri.conf.json`:
  - deb, rpm, AppImage, NSIS (per-user install), MSI, app and dmg;
  - macOS `minimumSystemVersion: 14.2` (cpal's CoreAudio backend requirement) with the hardened runtime and `Entitlements.plist` (`com.apple.security.device.audio-input` only);
  - `Info.plist` with `NSMicrophoneUsageDescription` and `NSAudioCaptureUsageDescription`;
  - deb/rpm depend on the ALSA runtime that the binary links.
- **Native runners per OS:**
  - `ci.yml` gains a Linux release build (`tauri build --no-bundle --ci`).
  - `desktop-package.yml` builds installers on Ubuntu 22.04, Windows and macOS (arm64 and x64). It runs only on manual dispatch or a `desktop-v*` tag, uploads artifacts with SHA-256 sums, and never creates a release.
  - Action versions are pinned to the current major tags, checked against the GitHub API on 2026-12-08.
- **Signing is opt-in through repository secrets.** Without them, artifacts are unsigned and named so. The full plan, including the remaining Windows thumbprint wiring, is in `docs/SIGNING.md`.
- **No updater** until a signing key and HTTPS update host exist.

## Consequences
- The first Windows and macOS compile will happen in CI. Platform-specific compile errors are possible and expected to be fixed there.
- Unsigned macOS builds are blocked by Gatekeeper until a tester allows them explicitly. Unsigned Windows builds trigger SmartScreen. This is acceptable for internal hardware testing only.
- **Unverified:** whether `NSAudioCaptureUsageDescription` is required for process taps. Apple's page needs JavaScript and could not be read. The key is harmless if it is not needed. The hardware matrix records how to settle it.
- The macOS 14.2 minimum excludes older Macs. The capture paths would need another backend to support them.
