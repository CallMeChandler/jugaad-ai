# Desktop packaging and code-signing plan

Status: **plan only.** No certificate has been bought, no secret is configured, and no signed build has been produced. Every artifact built so far is unsigned. Nothing in this repository holds signing material; it must never be committed or pasted into chat.

The facts below come from the Tauri 2 distribution docs (`v2.tauri.app/distribute/sign/{macos,windows,linux}`, checked 2026-12-08). Re-check them before the first signed release.

## What exists today

| Piece | Where | State |
|---|---|---|
| Bundle config | `apps/desktop/src-tauri/tauri.conf.json` → `bundle` | Targets deb, rpm, AppImage, NSIS, MSI, app, dmg. macOS minimum 14.2, hardened runtime on, entitlements file. Windows `digestAlgorithm: sha256`, per-user NSIS install. Linux deb/rpm declare the ALSA runtime dependency. |
| macOS privacy strings | `src-tauri/Info.plist`, which Tauri merges into the generated plist | `NSMicrophoneUsageDescription` and `NSAudioCaptureUsageDescription`. **Unverified:** whether the process-tap API requires the second key. Apple's page could not be read without JavaScript. |
| macOS entitlements | `src-tauri/Entitlements.plist` | `com.apple.security.device.audio-input` only (needed for the mic under the hardened runtime). No sandbox, no JIT, no disable-library-validation. |
| Local Linux build | `pnpm tauri build --bundles deb rpm` | **Built and inspected on this host** (see STATUS). Not installed (needs sudo). |
| CI packaging | `.github/workflows/desktop-package.yml` | Matrix linux-x64, windows-x64, macos-arm64, macos-x64. Manual dispatch or `desktop-v*` tag. Uploads artifacts plus `SHA256SUMS.txt` for 14 days. **Never run** (nothing pushed). Never publishes a release. |
| Cross-compilation from Linux | — | Not possible here: `aws-lc-sys` refuses the GNU toolchain for `x86_64-pc-windows-msvc`, and `objc2-exception-helper` needs Apple's toolchain. Native runners are required (ADR 0023). |

## macOS (Developer ID, outside the App Store)

1. An Apple Developer Program membership and a **Developer ID Application** certificate exported as `.p12`. An organisation, not an individual, should own the account.
2. Repository secrets (names exactly as the workflow reads them):
   - `APPLE_CERTIFICATE`: the base64 `.p12`.
   - `APPLE_CERTIFICATE_PASSWORD`.
   - `KEYCHAIN_PASSWORD`: a throwaway password for the CI keychain.
   - `APPLE_SIGNING_IDENTITY`: for example `Developer ID Application: <Org> (<TEAMID>)`.
3. Notarization. Tauri notarizes automatically when credentials are present. Prefer an App Store Connect API key:
   - `APPLE_API_ISSUER`, `APPLE_API_KEY` (the key ID), and `APPLE_API_KEY_PATH` (path to the `.p8`). The workflow still needs a step that writes the `.p8` from a secret to a temporary path.
   - The alternative is `APPLE_ID` + `APPLE_PASSWORD` (app-specific) + `APPLE_TEAM_ID`.
4. Verify on a clean Mac:
   - `codesign --verify --deep --strict --verbose=2 "Jugaad AI.app"`
   - `spctl -a -vvv -t install "Jugaad AI.app"`
   - `xcrun stapler validate` on the dmg.
   - First launch must show the microphone prompt with our usage string.
5. Without these secrets, CI builds are **unsigned**. Gatekeeper blocks them; testers must explicitly allow the app in System Settings → Privacy & Security. That is acceptable for internal hardware testing only.

## Windows (Authenticode)

1. Choose one route. Tauri documents all three:
   - **OV/EV certificate** (`.pfx`). Since 2023, CAs issue these on hardware tokens or cloud HSMs, so a plain `.pfx` in CI may not be obtainable.
   - **Azure Key Vault** via `relic` and a custom `signCommand`.
   - **Azure Artifact Signing** (formerly Trusted Signing) via a custom `signCommand`. This is likely the simplest route for an organisation that is eligible.
2. For the `.pfx` route, the workflow already imports `WINDOWS_CERTIFICATE` (base64) and `WINDOWS_CERTIFICATE_PASSWORD` into the user store. **Still missing:** passing `bundle.windows.certificateThumbprint` and a `timestampUrl` from the CA, for example via `pnpm tauri build --config '{"bundle":{"windows":{...}}}'`. Until that is added, Windows artifacts stay unsigned even with the secrets set.
3. For a cloud-HSM route, set `bundle.windows.signCommand` to the vendor's CLI. A custom `signCommand` is also the only way to sign when cross-compiling.
4. Verify: `signtool verify /pa /v` on the `.exe` and `.msi`, then install on a clean Windows 11 VM and note the SmartScreen behaviour (new certificates build reputation over time).
5. WebView2: the NSIS/MSI installers use Tauri's default bootstrapper (they download WebView2 when it is missing). Offline installers are not configured.

## Linux

- **deb / rpm:** distributed unsigned for now. Signing belongs to the repository (an apt/dnf repository with its own key), which does not exist. Publish `SHA256SUMS.txt` with each release, plus a detached GPG signature of that file once a release key exists.
- **AppImage:** Tauri can embed a GPG signature when building. Set `SIGN=1`, `SIGN_KEY=<key id>` and `APPIMAGETOOL_SIGN_PASSPHRASE`; `APPIMAGETOOL_FORCE_SIGN=1` makes a signing failure fatal. This is not configured, and AppImage was **not built locally** (Tauri downloads linuxdeploy at build time).

## Updater

The Tauri updater is **not enabled**. If it is added, its own signing keypair (`TAURI_SIGNING_PRIVATE_KEY` and its password) must be generated offline, with the private key stored only as a CI secret. Update manifests must be served over HTTPS from infrastructure we control.

## Release checklist (none of this has happened yet)

1. All CI gates green on each OS, plus the manual rows of `docs/HARDWARE_TEST_MATRIX.md` for that OS.
2. Signed and notarized macOS builds verified as above; signed Windows builds verified as above.
3. `SHA256SUMS.txt` published alongside the artifacts.
4. Release notes state what is untested.
5. A person, not the agent, approves publishing.
