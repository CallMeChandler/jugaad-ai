# jugaad.ai

An interview-first desktop copilot and mock-interview platform. It is for practice, and for live technical calls where the interviewer explicitly permits AI assistance and everyone consents to capture.

Jugaad uses ordinary desktop windows and visible capture controls. Its use policy prohibits proctoring bypass, auto-typing and covert recording.

For an authorized presentation, open **Presenter view** from a desktop session to read the selected answer in a separate window. Keep both Jugaad windows on the unshared display and select the presentation display in the meeting app. On KDE Plasma Wayland, the picker can create a virtual screen for the presentation. See the [Presenter view guide](docs/adr/0031-presenter-view.md).

On supported capture paths, authorised live sessions can use same-display Presenter privacy with separate organiser approval. Use a synthetic preview to check the audience view before revealing answers. [Setup and platform limits](docs/adr/0031-presenter-view.md#verify-a-physical-display-share)

In a session that allows screenshots, choose **Capture screen…** in Presenter, pick and review one image in the session window, then choose **Ask about screenshot**. Real image analysis requires a configured vision model. To try an illustrative visualization in mock mode, ask **Draw a sample chart of API requests**. [Snapshot flow](docs/adr/0017-explicit-screen-snapshots.md#presenter-handoff) · [Chart and diagram formats](docs/adr/0019-safe-flowchart-subset.md)

> **Status: alpha.** Mock mode (the default) runs offline with deterministic fixtures and synthetic data, with no keys and no paid calls. A real mode (Deepgram speech-to-text plus OpenAI answers, behind an operator daily budget) is implemented and tested against local fakes, but **has not been run against the live providers yet**. Storage is in-memory by default; PostgreSQL storage is available and tested locally (see below). See [docs/STATUS.md](docs/STATUS.md) for exactly what is tested and what isn't.

| Path | What it is |
|---|---|
| `services/api` | FastAPI backend: REST, realtime WebSocket, session state machine, mode/consent policy, question detection, retrieval, mock providers, sandboxed document parsing |
| `apps/desktop` | Tauri 2 + React desktop app (also runs as a browser preview); Rust native layer in `src-tauri` (cpal mic capture → 16 kHz frames → audio uplink) |
| `apps/web` | Next.js marketing site and dashboard (history, knowledge, account) |
| `packages/contracts` | Typed, versioned contracts (Zod mirrors of the Pydantic source plus exported JSON Schema/OpenAPI) and shared fixtures |
| `packages/ui` | Design tokens and brand mark shared by desktop and web |
| `fixtures` | Synthetic resume/JD, dialogue sets, question bank, canned answers |
| `docs` | Specs, [ADRs](docs/adr), [status](docs/STATUS.md), and the original [handoff note](docs/HANDOFF.md) |

## Prerequisites

Tested on Linux (Garuda/Arch, x86_64) with:
- Node 26 and pnpm 12.25.1
- uv 0.13 (provisions Python 3.12)
- Rust stable 1.100

For the desktop shell on Linux you need the Tauri system libraries: webkit2gtk-4.1, gtk3, libsoup3, librsvg, openssl, alsa-lib. Install them with your package manager; this repo never runs `sudo` for you.

If you have no system Rust, this repo supports a project-local toolchain in `.toolchain/` (gitignored, see [ADR 0002](docs/adr/0002-project-local-rust-toolchain.md)):

```sh
source scripts/toolchain-env.sh   # puts .toolchain/cargo/bin on PATH if present
```

## Run the local demo (no keys)

```sh
pnpm install
(cd services/api && uv sync)

# 1. backend, loopback only, mock providers + mock auth
cd services/api && uv run uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8000

# 2a. desktop app (native window, real microphone capture)
pnpm --filter @jugaad/desktop tauri dev
# 2b. ...or the same UI in a browser (no native capture)
pnpm --filter @jugaad/desktop dev            # http://127.0.0.1:1420

# 3. web dashboard (optional)
NEXT_TELEMETRY_DISABLED=1 pnpm --filter @jugaad/web dev   # http://127.0.0.1:3000
```

Configuration lives in a gitignored `.env` at the repo root (copy `.env.example`). The defaults are already mock mode. Never put real keys in chat or commits.

### Demo walkthrough

1. **Home** shows the synthetic demo profile (Meera, a fictional backend engineer) with her resume and a job description already loaded.
2. **New session → Practice**, role "Backend engineer", then **Start** and tick **Simulated interviewer**. A scripted interviewer speaks (marked *Simulated (mock)*), and questions are detected from the transcript.
3. Each detected question streams an answer that cites resume evidence as `[E1]`. Missing evidence is called out rather than invented. Try **Stop**, **Regenerate**, the style buttons, or type your own question (Enter to ask).
4. **Ctrl+Shift+P** pauses (answers are cancelled and capture is suspended). **Ctrl+Shift+E** ends. History lets you export Markdown for 15 minutes when content isn't saved.
5. In the desktop app, go to **Settings → Audio devices** and click **Test microphone** for a live level meter. Then create a session with microphone consent and select **Microphone** when starting. The header shows **CAPTURE ON** only while the device is actually open. Mock STT doesn't transcribe; it reports duration and level, which proves real audio arrived.
6. **Authorized live** requires both "organizer permits AI" and "participants consent" before the session can be created. **Restricted** sessions are preparation-only.
7. **Screenshots:** in a practice session, click **Screenshot** next to the question box. Choose **Capture screen…**, which opens your desktop's own screenshot dialog on Linux or the browser's picker in the preview. Alternatively choose an image file, or paste an image into the question box.
   - You always see a preview first; **Cancel** discards it.
   - **Attach** sends it with your next question only. It is kept in server memory for at most 15 minutes and never saved.
   - Mock mode can't read images and says so.
   - Authorized live sessions allow screenshots only if you opted in during consent.
8. **System audio (Linux, authorized live only):** in **Settings → System audio**, choose which output to capture (for example your headphones during a call) and test its level. Then create an authorized live session with system-audio consent and select it when starting. It needs PulseAudio or PipeWire (`pipewire-pulse`).
9. System-design answers draw simple boxes-and-arrows diagrams. Anything outside a small safe subset is shown as source.
10. **Mock interview:** go to **Practice → Mock interview**. Choose a track, difficulty, question types and interviewer style, then **Start mock interview**.
    - A simulated interviewer (rule-based, not an AI model) asks one question at a time with a time guide. It asks follow-ups when your answer misses a rubric point and offers hints on request.
    - Type your answer, or dictate it in the desktop app after giving microphone consent. **Ctrl+Enter** submits.
    - **End and review** gives a rubric review. Every "Evidence found" quotes your own words exactly; nothing is scored from content you did not write. Export it as Markdown or JSON.
    - The whole flow works from the keyboard.
11. **Settings → Platform support** shows what this install can capture: *Available*, *Not yet tested on this OS* or *Unavailable*. Only Linux has been tested on real hardware.

## Tests and checks

```sh
pnpm exec prettier --check .
pnpm typecheck && pnpm lint && pnpm test          # contracts, desktop, web unit tests

cd services/api
uv run ruff check . && uv run ruff format --check . && uv run mypy app
uv run pytest -q
# Postgres variants (repository contract, budget ledger, migrations) — dedicated *_test DB:
JUGAAD_TEST_DATABASE_URL="$(../../scripts/local-postgres.sh url jugaad_test)" uv run pytest -q
# ...and the whole API suite on Postgres storage:
JUGAAD_TEST_STORAGE=postgres JUGAAD_TEST_DATABASE_URL="$(../../scripts/local-postgres.sh url jugaad_test)" uv run pytest -q
uv run python scripts/export_contracts.py --check  # contract drift
uv run python scripts/e2e_smoke.py                 # needs the API running

cd apps/desktop/src-tauri                          # after: source scripts/toolchain-env.sh
cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test

cd apps/desktop && pnpm e2e                        # Playwright, desktop UI in Chromium
cd apps/web && pnpm e2e                            # Playwright, web build against the API
```

Hardware probe for native capture (Linux, uses your real microphone briefly; only levels and counters are printed):

```sh
cd apps/desktop/src-tauri && cargo build --example capture_probe
./target/debug/examples/capture_probe list
./target/debug/examples/capture_probe level alsa:pipewire 2
# full path: real mic → Rust engine → backend (API must be running)
cd services/api && uv run python scripts/native_uplink_smoke.py \
  ../../apps/desktop/src-tauri/target/debug/examples/capture_probe alsa:pipewire 6
```

With PipeWire you can target a specific input node by setting `PIPEWIRE_NODE=<node name>` on the probe.

System-audio spike (Linux). It creates a **private null sink**, plays a synthetic tone into it, captures that sink's monitor, and then unloads it. Your real outputs are never captured:

```sh
cd apps/desktop/src-tauri
JUGAAD_SYSTEM_AUDIO_SPIKE=1 cargo test --test system_audio_spike -- --ignored --nocapture
```

The screenshot portal tests (`cargo test --test portal_screenshot`) run against a fake portal on a private D-Bus daemon whose config cannot start real services. They never open a real screenshot dialog.

## Integrations, billing and code runs (M9/M10, local)

In local/test the API defaults to **mock GitHub** (synthetic repo) and **mock billing**
(no money moves). Open the web app → *Integrations* / *Plan & usage*.

```sh
# Optional sandboxed code runner (Linux; needs bubblewrap + systemd user session)
cd services/runner && uv sync && uv run jugaad-runner selftest
# The API's default socket is <repo>/.data/runner/runner.sock (override: JUGAAD_RUNNER_SOCKET)
uv run jugaad-runner serve --socket ../../.data/runner/runner.sock &
# then start the API with JUGAAD_CODE_RUNNER=local
# Gate scripts
cd ../api && uv run python scripts/billing_replay.py
uv run python scripts/slo_run.py --base http://127.0.0.1:8000   # against a running API
```

Deployment configs (untested locally): `infra/docker/`, `infra/deploy/compose.staging.yml`,
`docs/DEPLOY.md`, `docs/OBSERVABILITY.md`.

## Release-readiness checks (M11)

```sh
python3 scripts/license_audit.py              # license policy + CycloneDX SBOMs in .data/sbom
pnpm --filter @jugaad/web build && pnpm --filter @jugaad/desktop build
python3 scripts/secret_scan.py --bundles      # source + built client bundles
(cd apps/desktop/src-tauri && cargo audit)    # cargo install cargo-audit --version 0.23.0 --locked
cd services/api
uv run python scripts/soak.py --duration-s 7200 --concurrency 8 \
  --database-url-env JUGAAD_SOAK_DATABASE_URL --out .data/soak/report.json   # mock providers
uv run python scripts/admin_delete_account.py --subject '<subject>' --yes    # operator deletion
```

Status of every release blocker: `docs/RELEASE_READINESS.md`. Publicly claimable
capabilities: `docs/CAPABILITIES.md`.

## Desktop installers

```sh
source scripts/toolchain-env.sh
cd apps/desktop
pnpm tauri build --bundles deb rpm      # Linux: verified on this host (unsigned)
pnpm tauri build --bundles appimage     # downloads linuxdeploy at build time (untested here)
```

Windows (NSIS, MSI) and macOS (app, dmg; macOS 14.2+) installers must be built on those OSes. Cross-compiling from Linux fails (ADR 0023). `.github/workflows/desktop-package.yml` builds all of them on native runners when started manually; it has never been run. All builds are **unsigned**. The signing plan is in [docs/SIGNING.md](docs/SIGNING.md), and per-OS manual checks are in [docs/HARDWARE_TEST_MATRIX.md](docs/HARDWARE_TEST_MATRIX.md).

## Real providers (optional, paid)

Real mode sends audio to Deepgram and questions to OpenAI. Keys stay on the backend. Set these in your gitignored `.env`, never in chat or commits; `.env.example` documents each one.

| Variable | Notes |
|---|---|
| `JUGAAD_PROVIDER_MODE=real` | Mock is the default; nothing paid runs without this. |
| `JUGAAD_BUDGET_USD_PER_DAY` | Must be > 0. Calls that would exceed it are refused, and capture pauses once it is spent (resets 00:00 UTC, per API process). |
| `JUGAAD_DEEPGRAM_API_KEY`, `JUGAAD_DEEPGRAM_MODEL` | Model name from Deepgram's current docs. |
| `JUGAAD_DEEPGRAM_USD_PER_MINUTE` | Your price from Deepgram's pricing page. Used only for the budget. |
| `JUGAAD_OPENAI_API_KEY`, `JUGAAD_OPENAI_FAST_MODEL`, `JUGAAD_OPENAI_STRONG_MODEL` | Model IDs from OpenAI's current model list. The strong model handles coding and system design. |
| `JUGAAD_OPENAI_PRICES` | Single-line JSON of USD per million tokens for each model above, e.g. `{"<model>":{"input_per_mtok":"…","output_per_mtok":"…"}}`. The API refuses to start without it. |
| `JUGAAD_OPENAI_VISION_MODEL` (optional) | Used only for questions with a screenshot. Pick a model OpenAI documents as accepting image input, and price it. Blank = screenshots are refused with nothing sent. `JUGAAD_OPENAI_IMAGE_DETAIL` (auto/low/high) and `JUGAAD_OPENAI_IMAGE_RESERVE_TOKENS` tune the request and the budget hold. |

Startup fails with a clear message if anything is missing. Prices are never guessed: copy them from the providers' pricing pages. Requests use `store: false`, and there are no automatic retries.

Opt-in live checks make small paid calls (one short answer and about 1 s of audio). The keys must already be in your shell environment; these tests do not read `.env`:

```sh
cd services/api
JUGAAD_RUN_PROVIDER_TESTS=1 uv run pytest -m provider tests/test_openai_live.py tests/test_deepgram_live.py
```

## PostgreSQL storage (optional)

Memory storage (the default) loses everything when the API restarts. With PostgreSQL 18 + pgvector, your documents, session list and opted-in history persist:
- Content of sessions that don't opt in to saving is never written to the database.
- Saved content is purged after its retention period.
- Deleting a document also deletes its stored original.

Get a database in one of three ways:

```sh
# a) No Docker, no sudo (Arch-based hosts; see docs/adr/0015-local-postgres-toolchain.md):
scripts/local-postgres.sh init            # Unix socket only; then `start` / `stop` / `status`
scripts/local-postgres.sh url             # prints the JUGAAD_DATABASE_URL to use

# b) Docker (untested here): set JUGAAD_PG_PASSWORD in .env, then
docker compose --env-file .env -f infra/compose.yml up -d postgres

# c) Any PostgreSQL 16+ with the pgvector extension available.
```

Then set `JUGAAD_STORAGE=postgres` and `JUGAAD_DATABASE_URL=postgresql+asyncpg://…` in `.env` and migrate:

```sh
cd services/api && uv run alembic upgrade head
```

The API never migrates on its own. `/health/ready` reports `storage: unavailable` until the schema is current. Document originals go to `JUGAAD_OBJECT_STORE_DIR` (default `.data/objects`, private permissions).

## Guardrails

See [CLAUDE.md](CLAUDE.md). In short:
- Mock mode is the default, and the UI always labels mock versus real.
- No paid API calls without explicit real mode and a budget.
- Provider keys stay on the backend only.
- Content isn't retained by default.
- The native capability set is least-privilege: event listening, eleven commands (audio plus the user-initiated screenshot), and no filesystem, shell or HTTP access.
- Screenshots and system audio start only from your action, always show a preview or a visible capture indicator, and use the OS-provided dialogs and devices.
- The audio uplink may only connect to loopback or a build-time allowlisted `wss://` host.
