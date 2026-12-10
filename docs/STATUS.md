# Implementation status

Last updated: 2026-12-09. Dev host: Garuda Linux (Arch), Wayland, PipeWire 1.6.12, x86_64, ALC236 analog mic plus a Bluetooth headset. **Only Linux has been exercised. Windows and macOS are untested**: their code paths have never been compiled (cross-compiling from Linux fails, ADR 0023, and CI has never run).

| Milestone | Status | Evidence |
|---|---|---|
| M0 scaffold | Done | pnpm workspace; FastAPI; contracts with drift check; desktop (Vite + Tauri 2); Next.js web; `infra/compose.yml`; `.github/workflows/ci.yml`; lockfiles (`pnpm-lock.yaml`, `uv.lock`, `Cargo.lock`). Compose and CI are **written but never executed** (no Docker locally; nothing pushed). Postgres runs from a project-local toolchain instead (ADR 0015). |
| M1 mock vertical slice | Done | Desktop UI plus real backend in mock mode: typed and simulated questions, streamed grounded answers, cancel/regenerate/styles, pause/resume, reconnect with replay, export. Playwright E2E passes. |
| M2 Linux mic capture | Done on Linux | cpal (ALSA → PipeWire) → downmix → rubato sinc resample to 16 kHz → 100 ms s16le frames → audio-role WebSocket uplink. The device test meter works. Verified on real hardware (below), including pause/stop releasing the device. |
| M3 Deepgram STT adapter | Done; fake-server tested; **real API untested** (no key) | `app/providers/deepgram_stt.py`: header auth, linear16/16 kHz params, utterance assembly, KeepAlive, CloseStream drain, bounded reconnect with 5 s replay plus coalesced `provider_reconnect` gaps, content-free latency logging. 13 tests against a local fake server speaking the documented protocol, a runtime test for gap → `audio.gap`, and an opt-in real-API test (`-m provider`, skipped). |
| M4 OpenAI LLM, budget, real mode end to end | Done; mock-transport tested; **real API untested** (no key) | `app/providers/openai_llm.py`: Responses API streaming (`store: false`), fast/strong model routing, refusal/incomplete/failed/error events, HTTP and quota error mapping without provider text, truncation detection, cancel closes the HTTP stream. `app/budget.py`: operator daily USD guard; each answer reserves its worst case before sending and settles to reported usage; STT charged per metering flush; when the budget is spent the session pauses (mic released) and start/resume are refused. Prices come only from `JUGAAD_OPENAI_PRICES` and `JUGAAD_DEEPGRAM_USD_PER_MINUTE`. `build_providers` returns OpenAI plus Deepgram in real mode. 21 adapter tests, including a real-mode app run where only the HTTP transport is fake; 18 budget/config tests; an opt-in live test (`-m provider`, skipped). ADR 0014. |
| M5 storage, auth, documents, retrieval, history | Done for the backend, on Linux with local PostgreSQL 18.7 + pgvector 0.8.7. **Client sign-in flow not built** (needs an identity-provider choice). Embeddings **real API untested**. | Postgres repository and Alembic `0001` with composite `(id, user_id)` foreign keys, so the database itself rejects cross-tenant links. Unsaved content and pasted JDs never reach the database. Retention purge and deletion jobs (originals in a private 0700/0600 file store). Shared budget ledger with row locking. OpenAI embeddings adapter, metered and budgeted, with hybrid retrieval. OIDC verification tested with local keys. 22 repository contract tests run on both backends; the whole API suite also passes on Postgres. Postgres exposed a real bug (REST consent not reaching a live session), now fixed. ADRs 0015, 0016. |
| M6 snapshots, answer formats, Linux system audio | Done on Linux. **Real portal screenshot and in-app system-audio session untested** (see below). Vision **real API untested**. | **Snapshots** (ADR 0017):
- Every capture is explicit: the desktop's own portal dialog (interactive), the browser picker, a file, or paste. The user then sees an in-app preview with Attach/Cancel.
- Server: raw-body upload with no disk spooling; magic-byte check; sanitized in a resource-limited child process (Pillow 13: bomb limit, first frame, EXIF orientation, ≤2048 px, re-encoded so metadata is dropped).
- Memory-only store: 15 min TTL, 3 per session, dropped at session end or delete, never persisted.
- Policy: restricted refused; authorized live only with `screen_snapshots` consent.
- Real mode sends `input_image` to an explicitly configured, priced `JUGAAD_OPENAI_VISION_MODEL` (no fallback). Mock says it cannot read images.

**Formats:** richer coding (baseline → optimized, walkthrough, tests) and system-design (requirements, components, data flow, storage, bottlenecks, failure modes) guidance and fixtures. Diagrams are drawn from a validated flowchart subset as plain SVG; Mermaid is not shipped (ADR 0019).

**System audio** (ADR 0018): cpal PulseAudio host, monitor sources only, explicit output choice, a separate engine and uplink, an explicit consent checkbox, and a combined capture indicator. Verified on a private null sink. |
| M7 mock interviewer, question bank, hints, rubric, export, accessibility | Done (mock / rule-based) | **Question bank v2** (`fixtures/questions/bank.json`): 24 questions over 4 tracks. Each rubric dimension has signals, a probe and a drill.

**Simulated interviewer** (`app/practice/interview.py`): deterministic and rule-based, *not* an AI model, and says so. Selection is seeded; there are time guides; follow-ups probe rubric dimensions not yet observed; hints then the rubric checklist; skip; early end marks the rest "not reached".

**Review** (`app/practice/review.py`): each "Evidence found" quotes an exact substring of the candidate's own text. A property test checks this across the whole bank. Also: filler and pace statistics for voice answers, notes (hints used, checklist seen first, over time, "code was not run"), drills, a study plan and explicit limits. Markdown export neutralises code fences; JSON export too.

**API:** `/v1/practice/{id}/interview|answer|hint|skip|review|export`. It is tenant-scoped, kept in a bounded TTL store, and persisted only with `save_content`.

**Flow:** `sessions.flow` with Alembic `0002`. Mock interviews refuse coaching: no `question.ask`, no snapshots, mic only.

**Desktop:**
- setup form;
- interview page with timer, question queue, conversation, hints, Ctrl+Enter;
- desktop dictation after explicit mic consent;
- review page;
- History integration.

**Accessibility:** an axe-core sweep of every page in dark and light themes, plus 200% text and reduced motion. It found and fixed a sidebar contrast failure and an unlabelled file input. ADRs 0020, 0021. |
| M8 Windows/macOS adapters, packaging, native CI, signing plan | Done as code and plan. **Windows/macOS never compiled or run; no signed build.** | **Adapters** (ADR 0022):
- cpal WASAPI loopback (Windows) and CoreAudio process tap (macOS 14.6+) for system audio, on output devices only and only for the `system` source; the mic can never become loopback (unit-tested).
- `platform_info.capabilities` reports `available / untested / unavailable` per feature. Linux is available; Windows and macOS are untested.
- The UI shows these states verbatim:
  - Settings → Platform support;
  - the system-audio card and session switches, disabled with the reason when unavailable, warning when untested;
  - screenshots use the native portal only where the method is `xdg_portal`, otherwise the webview picker.

**Packaging** (ADR 0023):
- Tauri bundle config: deb/rpm/AppImage/NSIS/MSI/app/dmg; macOS 14.2 minimum, hardened runtime, `Info.plist` usage strings, a mic-only entitlement; ALSA runtime dependency for deb/rpm.
- deb + rpm built and inspected here.
- CI: `ci.yml` adds a Linux release build. `desktop-package.yml` builds every OS on native runners, unsigned unless secrets exist, with SHA-256 sums, and never publishes.

**Plans:** `docs/SIGNING.md` (signed-builds plan) and `docs/HARDWARE_TEST_MATRIX.md` (15 rows × 4 targets, with manual procedures). |
| M9 Isolated runner, read-only GitHub, model routing, BYOK | Done (API, web, desktop); **runner local/test only** | **Runner** (`services/runner`, ADR 0024, `docs/security/RUNNER_REVIEW.md`): bubblewrap + systemd scope + seccomp + rlimits; refuses jobs until a 16-check isolation self-test passes (passes here). API: `/v1/runs` (capabilities/create/get), quota `runner_seconds`, rate limit, idempotency, hash-only storage, 1 h expiry; restricted sessions refused; `local` refused outside local/test.<br>**Routing** (ADR 0025): Anthropic fallback via the official SDK, only with operator config **and** user opt-in (`PUT /v1/me/preferences`); failover only before the first token, once, announced by `answer.rerouted` (desktop shows it); circuit breaker; provider concurrency cap.<br>**BYOK** (ADR 0026): session-memory-only keys via `/v1/sessions/{id}/byok`, metered as `byok_*`.<br>**GitHub** (ADR 0027): device flow, AES-GCM tokens, refresh/rotation, revocation (user and external), repo import with secret/binary/vendored filters, `repository` documents with `path:Lx-Ly` chunks, evidence links to the commit; mock mode with a synthetic repo. Web: Integrations page. **Desktop (M11 carry-over, ADR 0030):** Settings → AI providers (fallback opt-in; own keys saved only in the OS keyring via `keyring` 4.2), GitHub, Plan & usage, Your data; in-session "Use my … key"; "Run…" on code blocks of finished answers opens a review-then-run dialog (never runs on its own). |
| M10 Billing, quotas, dashboard, deploy configs, observability | Done as code + local verification; **never deployed; Stripe never called** | **Billing** (ADR 0028): mock provider (local pages, signed webhooks) and Stripe test-mode adapter; verified webhooks, dedupe, reconciliation by refetch; live keys/events refused. Web: Plan & usage page (meters, warnings, checkout/portal).<br>**Quotas/capacity** (ADR 0029): shared `quota_holds` (Postgres row lock), global active-session cap, per-user rate limits, 80 %/100 % warnings.<br>**Observability:** `/metrics` (token-gated, route templates only), richer `/health/ready`, `docs/OBSERVABILITY.md`.<br>**Deploy:** API/web Dockerfiles, `infra/deploy/compose.staging.yml`, CI `runner` + `containers` jobs + billing replay, `docs/DEPLOY.md`.<br>**Gate scripts:** `scripts/billing_replay.py`, `scripts/slo_run.py`. |
| M11 Release readiness | Done as far as one Linux host allows; **not release-ready** (`docs/RELEASE_READINESS.md`: blockers 5–8 need hardware, accounts, counsel, independent review) | **Account export/deletion** (ADR 0030): `GET /v1/me/export`, `DELETE /v1/me` (typed confirm; refused while a plan renews; revokes GitHub; stops runtimes; one-transaction cascade + deletion jobs), web + desktop UI, operator script `scripts/admin_delete_account.py`.<br>**Release tests:** 21-route cross-tenant matrix (strict 404), deletion leaves no `user_id` row in any table (Postgres), log canary test.<br>**Supply chain:** `scripts/license_audit.py` (policy + CycloneDX SBOMs; 0 denied), `scripts/secret_scan.py` (source + built bundles; 0 findings), `cargo audit` (0 vulnerabilities), CI `supply-chain` job.<br>**Soak:** `scripts/soak.py` (own API process, Postgres, abandoned sessions, RSS/CPU/FD sampling).<br>**Docs:** `RELEASE_READINESS.md`, `CAPABILITIES.md`, `INCIDENT_RESPONSE.md`, `SUPPORT.md`, `LICENSES.md`, `security/SELF_ASSESSMENT.md`; web `/privacy` rewritten, `/terms` (draft); request IDs shown with server errors. |

## Run (verified commands)

See README.md for the full list. Key ones:

```sh
pnpm install && (cd services/api && uv sync)
cd services/api && uv run uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8000
source scripts/toolchain-env.sh && pnpm --filter @jugaad/desktop tauri dev   # verified: window loads, calls API
pnpm --filter @jugaad/desktop dev                                           # browser preview
NEXT_TELEMETRY_DISABLED=1 pnpm --filter @jugaad/web dev                     # web on 127.0.0.1:3000

# Postgres storage (verified): local cluster, migrate, run
scripts/local-postgres.sh init        # once; afterwards: scripts/local-postgres.sh start
export JUGAAD_STORAGE=postgres JUGAAD_DATABASE_URL="$(scripts/local-postgres.sh url)"
cd services/api && uv run alembic upgrade head && uv run uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8000
```

## Gates — M11 (2026-12-09, this Linux host)

| Command | Result |
|---|---|
| `services/api`: `uv run pytest -q` (no test DB) | **343 passed, 36 skipped** |
| with `JUGAAD_TEST_DATABASE_URL` | **377 passed, 2 skipped** (both opt-in live-provider tests) |
| plus `JUGAAD_TEST_STORAGE=postgres` | **377 passed, 2 skipped** |
| `ruff check`, `ruff format --check`, `mypy app`, `export_contracts.py --check` | clean (73 files); contracts up to date |
| `pnpm test` | contracts 71 ✓, desktop 64 ✓, web 3 ✓ |
| `pnpm typecheck`, `pnpm lint`, `prettier --check` | clean |
| `apps/web` `pnpm exec playwright test` | **8 passed** (adds account export → typed-confirm delete, with axe) |
| `apps/desktop` `pnpm e2e` | **10 passed** (axe sweeps include the new Settings cards, both themes) |
| Rust: `cargo fmt --check`, `cargo clippy --all-targets -- -D warnings`, `cargo test` | clean; **34 passed** (29 lib incl. 2 new keyring tests, 5 portal), 1 opt-in ignored. Needed two `clippy` fixes that the MSRV bump to 1.88 enabled (`as_chunks`, `is_multiple_of`; behaviour unchanged) |
| `cargo audit` (cargo-audit 0.23.0 in `.toolchain`, 1,629 advisories) | **0 vulnerabilities**; 4 "unmaintained" warnings with no patched version, accepted and tracked: zbus-5 `zvariant`/`zvariant_derive`/`zbus_names` (via `keyring`) and `chrono` (via Tauri's `tauri-utils` → `serde_with`); yanked `serde` 1.0.229 updated to 1.0.230 |
| `python3 scripts/license_audit.py` | **0 denied**; 14 review items (MPL-2.0, LGPL-3.0 libvips server-side, CC-BY data) in `docs/LICENSES.md` |
| `python3 scripts/secret_scan.py --bundles` (after web + desktop builds) | **401 files, 0 findings** (scanner self-test: 4/4 planted fakes caught) |
| `scripts/soak.py --duration-s 7200 --concurrency 8` (Postgres, mock) | **Run 1 failed** (12-09 13:15): 339k `quota_exhausted` (soak reused one user per worker) and a real leak: runtimes of sessions dropped before Start (status READY) were never reaped, 9,752 retained, RSS +612 MB. Fixed: janitor ends any client-less live runtime after the reconnect grace (`test_janitor_reaps_abandoned_ready_session`); fresh identity per soak session; 20-min warm-up. **Run 2 passed** (15:3x–17:3x): 12,219 sessions (1,218 abandoned mid-answer, 1,198 reaped by the janitor), 44,004 answers, **0 errors**; first text p50 35.5 ms / p95 53.9 ms, every 10-min window p95 ≤ 59 ms; RSS 97 → max 155 → end 132 MB (growth after warm-up −18.9 MB); live runtimes steady at ~170–180; FDs 8 → 11. Mock providers: transport/storage path only. |
| Live providers (opt-in, `JUGAAD_RUN_PROVIDER_TESTS=1 uv run --env-file ../../.env pytest -m provider`) | **2 passed**: Deepgram `nova-3` live stream; LLM via the user's **third-party OpenAI-compatible proxy** (aicredits.in, `openai/gpt-6-luna`, Responses API, `store:false`): streamed text and provider-reported usage. Not tested against api.openai.com directly. |
| Real-mode end to end (`slo_run.py --sessions 1 --questions 2`, memory storage, daily cap $0.20) | 2/2 answers; first text p50 1609 ms / p95 2361 ms; complete p95 2890 ms (one run, n=2, not a baseline) |
| Windows/macOS, CI, Docker | **not run** (no hardware, nothing pushed, no Docker) |

## Gates — M9 + M10 (2026-12-09, this Linux host)

| Command | Result |
|---|---|
| `services/api`: `uv run pytest -q` (no test DB) | **334 passed, 34 skipped** |
| with `JUGAAD_TEST_DATABASE_URL` | **366 passed, 2 skipped** (both opt-in live-provider tests) |
| plus `JUGAAD_TEST_STORAGE=postgres` | **366 passed, 2 skipped** |
| `alembic upgrade head` (0002 → 0004 on the dev DB) + `alembic check` | no drift |
| `ruff check`, `ruff format --check`, `mypy app` | clean (72 files) |
| `scripts/export_contracts.py --check` | up to date |
| `services/runner`: `ruff`, `mypy`, `pytest -q` | clean; **21 passed** (real sandbox, Python/JS/C++/Java) |
| `jugaad-runner selftest` (earlier this milestone) | 16/16 isolation checks passed |
| `uv run python scripts/billing_replay.py --seeds 10` | **pass**: 30 shuffled replays with 90 duplicates, plan always matches provider state |
| `scripts/slo_run.py --sessions 25 --questions 4` vs a local API on Postgres, **mock providers** | **pass**: 100/100 answers, 0 errors; question→first text p50 102 ms, p95 213 ms (transport/API path only, NOT model latency) |
| `pnpm test` | contracts 69 ✓, desktop 55 ✓, web 3 ✓ |
| `pnpm typecheck`, `pnpm lint`, `prettier --check` | clean |
| `apps/web` `pnpm exec playwright test` | **7 passed** (adds mock billing checkout→plan→portal cancel and mock GitHub connect→import→disconnect, both with axe) |
| `apps/desktop` `pnpm e2e` | **10 passed** |
| `pnpm audit --audit-level high`, `pip-audit --strict` | no known vulnerabilities |
| Rust / Tauri | **not re-run** (no Rust changes in M9/M10) |
| Docker images, staging compose, new CI jobs | **not run** (no Docker here; CI never run) |

## Gates — M7 + M8 (2026-12-09, this Linux host)

| Command | Result |
|---|---|
| `pnpm exec prettier --check .` | clean |
| `pnpm typecheck` / `pnpm lint` | clean (contracts, desktop, web) |
| `pnpm test` | contracts 57 ✓, desktop 54 ✓ (adds mock interview, review, platform info, the screenshot path off Linux), web 3 ✓ |
| `services/api`: `uv run pytest -q` without a test database | **263 passed, 24 skipped** (22 Postgres variants plus the 2 opt-in live-provider tests) |
| same, with `JUGAAD_TEST_DATABASE_URL` set to the local cluster | **285 passed, 2 skipped** |
| same, plus `JUGAAD_TEST_STORAGE=postgres` (whole API suite on Postgres) | **285 passed, 2 skipped** |
| `uv run alembic upgrade head` (0001 → 0002 on the dev DB), then `uv run alembic check` | upgraded; no drift |
| `uv run ruff check .`, `ruff format --check .`, `mypy app` (strict) | clean; mypy 58 files OK |
| `uv run python scripts/export_contracts.py --check` | up to date (adds `fixtures/practice.v1.json`) |
| `src-tauri`: `cargo fmt --check`, `cargo clippy --all-targets --locked -- -D warnings` | clean (Linux target only) |
| `cargo test --locked` | **27 unit + 5 fake-portal passed**; spike ignored by default |
| `JUGAAD_SYSTEM_AUDIO_SPIKE=1 cargo test --test system_audio_spike -- --ignored` | **passed again after the loopback refactor**. Private null sink, 48 kHz stereo, peak 0.500, 27 engine frames. The sink was removed afterwards (verified with `pactl`). |
| `cargo check --target x86_64-pc-windows-msvc` / `aarch64-apple-darwin` | **fail before reaching our code**: `aws-lc-sys` refuses the GNU compiler for MSVC, and `objc2-exception-helper` needs Apple's SDK. Native runners are required (ADR 0023). |
| `pnpm tauri build --bundles deb rpm` | **built**. `Jugaad AI_0.1.0_amd64.deb` and `Jugaad AI-0.1.0-1.x86_64.rpm`, 3.5 MiB each, release binary 8.1 MB. deb Depends: `libasound2 \| libasound2t64, libwebkit2gtk-4.1-0, libgtk-3-0`. **Not installed** (needs sudo). |
| AppImage, NSIS, MSI, app, dmg | **not built** (AppImage downloads linuxdeploy at build time; the others need their OS) |
| `.github/workflows/*.yml` | YAML parses; action major versions checked against the GitHub API. **Never run.** |
| `apps/desktop`: `pnpm e2e` (Playwright, Chromium) | **10 passed**: full keyboard mock interview → review → export → History; early end; axe in dark and light; 200% text, reduced motion, no horizontal overflow; Settings shows browser-preview platform support |
| `apps/web`: `pnpm e2e` | **5 passed** (adds an axe sweep over 9 pages) |
| `pnpm audit --audit-level high`; `uvx pip-audit --strict` on the `uv export` output | no known vulnerabilities |

### Native capture on real hardware (Linux)

- `capture_probe list`: ALSA devices enumerated via cpal (the ALSA `null` PCM is now hidden).
- `capture_probe level alsa:pipewire 2` with `PIPEWIRE_NODE=<analog input>`: real levels, 10 status events/s. The PipeWire source-output count went 0 → 1 → 0.
- `scripts/native_uplink_smoke.py` (real mic → Rust engine → audio-role socket → backend) **PASSED**:
  - 52–58 frames sent, 0 dropped.
  - Pause in the middle released the device while the process was alive. With another app's stream as baseline, source-outputs went 1 → 2 → 1 → 2 → 1.
  - The server emitted `audio.gap` with reason `client_discontinuity` for the pause.
  - Mock STT reported "4.0 s of mic audio received, peak −27 dBFS".
- Found and fixed through hardware testing (both have regression tests):
  - Full-scale device-open transient → 300 ms warm-up discard (ADR 0011).
  - Initial status reported 0 dBFS before any audio.
- The Bluetooth headset mic was deliberately **not** used, because opening it switches the headset to its low-quality call profile.
- **Not tested:**
  - The capture hook inside the real Tauri webview (`useNativeCapture`). The engine path is proven via the probe, and the hook is unit-tested for phase mapping only. GUI automation needs `WebKitWebDriver` plus `tauri-driver`. WebKitWebDriver isn't installed and needs a system package; this agent won't run sudo.
  - Device hot-unplug.
  - Long sessions (> 10 s).

### M6 on real hardware (Linux, KDE Plasma Wayland, PipeWire 1.6.12)

**System-audio spike** (`tests/system_audio_spike.rs`):
- It loaded a private null sink `jugaad_spike` and checked that the default output (the user's Bluetooth headset) did not change.
- The monitor was listed as "Sound playing on: JugaadSpike". Opened directly, it ran at 48 kHz stereo and captured the synthetic 440 Hz tone at peak 0.500.
- Through the full Rust engine: 27 × 100 ms frames, all tagged `system`, peak 16383 after resampling to 16 kHz.
- The sink was unloaded afterwards. The user's real outputs were never captured.
- The backend test `test_authorized_live_system_audio_frames_are_transcribed_as_other_participants` covers the server side of `system` frames.

**Screenshot portal:** tested only against a fake `org.freedesktop.portal.Screenshot` on a private `dbus-daemon`. Paths covered: success, user cancel, refusal, no portal, non-image result.
- **Incident during development:** the first version of that test used `dbus-daemon --session`, which can start real services. On the "no portal" case it started the desktop's real `xdg-desktop-portal-kde` on the private bus. After about 30 s that returned "cancelled", so nothing was captured, but a screenshot dialog may have appeared on screen.
  - The stray process (bound only to the dead test bus) was stopped.
  - The test bus now uses a minimal config with no service directories and a cleared environment, so it cannot start or reach real services.

**Not tested:**
- A real portal screenshot inside the Tauri app (needs a person to choose and confirm in KDE's dialog).
- Where KDE's portal saves the file.
- System audio inside a real authorized-live session in the Tauri GUI.
- Pure-ALSA systems (no monitor sources).
- Windows and macOS.

## What exists

**Backend (`services/api`)**
- Settings guardrails; structured redacting logs; error envelope.
- REST: sessions, consent, connect ticket, export, documents, usage, me, health.
- Realtime WS:
  - first-message ticket auth with `role: control|audio`;
  - bounded replay log with gap and snapshot;
  - rate and size limits; heartbeat.
- Session state machine (`session.state` now carries `started_at`). Mode policy enforced server-side.
- Question detector; BM25 retrieval; fenced prompts; deterministic FakeLLM and FakeSTT; usage reservations; sandboxed parsing.

**Contracts:** Pydantic source, then JSON Schema and OpenAPI. Zod mirrors are checked against shared fixtures. Binary audio frame v1 vectors are checked by the Python, TS and Rust tests.

**Desktop:**
- Pages: home, new session (consent), session (transcript, questions, answer, composer), practice, knowledge, history, settings.
- Native layer (`src-tauri`):
  - least-privilege capability: `core:event` listen/unlisten plus 15 explicit app-command permissions (adds `list_system_audio_sources`, `take_screenshot` and four BYOK keyring commands for fixed providers only);
  - CSP;
  - ordinary visible window;
  - mic stopped on exit.
- `useNativeCapture` keeps the device in step with server state:
  - running → open;
  - paused/reconnecting → released;
  - ended or page left → stopped.
- The capture indicator lights red only while every requested device (mic and/or system audio) actually reports capturing.
- Screenshot flow: Screenshot button → capture (portal or browser picker), choose a file, or paste → preview with a privacy warning → Attach or Cancel → a chip for the next question. The button is disabled with the reason when consent excludes screenshots.
- Settings → System audio: choose an output monitor and run a level test (never sent anywhere).

**Web (`apps/web`):**
- Pages: landing, plans (limits only, "Not priced yet"), privacy, terms (draft), support, sign-in (local mock or an honest "not configured"), dashboard, history (export/delete), knowledge (upload/delete), account and privacy.
- Security headers include a Permissions-Policy denying mic, camera and display-capture.

## ADRs

`docs/adr/0001`–`0030` (0030 account export/deletion, desktop keyring BYOK and Run-code UI; 0024 runner, 0025 visible approved failover, 0026 BYOK in session memory, 0027 GitHub device flow, 0028 billing reconciliation/test mode, 0029 shared quotas, capacity and metrics):
1. TS 6 pin
2. local Rust toolchain
3. Pydantic contracts
4. WS ticket auth
5. memory storage
6. direct upload
7. "unknown" system speaker
8. mock STT stats
9. Python 3.12
10. audio-role uplink
11. capture buffering and warm-up
12. rustls aws-lc-rs
13. Deepgram utterance assembly and reconnect
14. OpenAI Responses adapter, model routing, operator budget guard
15. project-local PostgreSQL + pgvector toolchain
16. Postgres storage: DB-enforced tenancy, content minimisation, deletion jobs, shared budget
17. explicit, ephemeral screen snapshots
18. Linux system audio via PulseAudio monitor sources (spike)
19. a validated flowchart subset instead of the Mermaid library
20. a rule-based mock interviewer and evidence-quoting review
21. `sessions.flow` (coaching vs mock interview)
22. cross-platform capture via cpal, with honest per-OS capability states
23. packaging on native CI runners, unsigned until a person provisions certificates

## Measured (mock mode only; not representative of real providers)

- Detector held-out set (n = 10 questions, already seen): P 1.0, R 0.9, F1 0.947. Kind classification 4/9 (weak). A fresh held-out set is needed before any claim.
- Native: about 100 ms frames; status at 10 Hz; uplink queue 5 s.
- SLO run (M10) and 2-hour soak (M11): see the gate tables. Transport/API path only.

## Blockers and missing dependencies

- **Docker:** not installed, so `infra/compose.yml` and the CI Postgres service are untested. Postgres itself is verified via the local toolchain (ADR 0015).
- **Identity provider:** none chosen. The OIDC verifier works (tested with local keys), but the web and desktop apps have no sign-in flow until an IdP (issuer, audience, client ID, redirect URIs) is picked.
- **Deepgram live verification:** to run the opt-in check, put the key in your shell env (not chat) and run: `JUGAAD_RUN_PROVIDER_TESTS=1 JUGAAD_DEEPGRAM_API_KEY=… JUGAAD_DEEPGRAM_MODEL=… uv run pytest -m provider tests/test_deepgram_live.py` (≈1 s of audio).
- **OpenAI live verification:** `JUGAAD_RUN_PROVIDER_TESTS=1 JUGAAD_OPENAI_API_KEY=… JUGAAD_OPENAI_FAST_MODEL=… uv run pytest -m provider tests/test_openai_live.py` (one short answer).
- **Provider keys and prices:** none configured, by design. Real mode needs these in `.env` (never paste them in chat); startup names any that are missing:
  - `JUGAAD_PROVIDER_MODE=real`, `JUGAAD_BUDGET_USD_PER_DAY>0`
  - `JUGAAD_DEEPGRAM_API_KEY`, `JUGAAD_DEEPGRAM_MODEL`, `JUGAAD_DEEPGRAM_USD_PER_MINUTE`
  - `JUGAAD_OPENAI_API_KEY`, `JUGAAD_OPENAI_FAST_MODEL`, optional `JUGAAD_OPENAI_STRONG_MODEL`, and `JUGAAD_OPENAI_PRICES` (JSON) covering both
  - optional `JUGAAD_OPENAI_EMBEDDING_MODEL` (and its price in `JUGAAD_OPENAI_PRICES`) for semantic retrieval
  - optional `JUGAAD_OPENAI_VISION_MODEL` (and its price) for screenshot questions. It must be a model OpenAI documents as accepting image input; it is not guessed here.
- **GUI-level desktop E2E:** needs `WebKitWebDriver` (system package) plus `tauri-driver`.
- **CI:** never run (nothing pushed). The first Windows and macOS compiles will happen there.
- **Windows and macOS hardware:** none available. Every Windows and macOS row of `docs/HARDWARE_TEST_MATRIX.md` is untested.
- **Code-signing:** no Apple Developer ID, Windows certificate or AppImage GPG key. These must be bought or provisioned by a person, as repository secrets (`docs/SIGNING.md`). Windows signing additionally needs the certificate thumbprint wired into the build.
- **M9/M10 external accounts (none configured, by design):** a GitHub App (client ID/secret, slug, device flow on), `JUGAAD_SECRETS_KEY`, Anthropic key + model IDs + prices for fallback, Stripe **test** secret key + webhook secret + price IDs, `JUGAAD_METRICS_TOKEN`, and a staging host. Put them in `.env` (never in chat); `.env.example` lists every name.
- **sudo:** needed to install the built deb/rpm and to install `WebKitWebDriver` for GUI-level E2E; the agent does not run it.

## Known limitations

- Memory storage remains the default. Postgres must be chosen explicitly (`JUGAAD_STORAGE=postgres`).
- With memory storage, the budget ledger is per process. With Postgres it is shared and atomic.
- Plan-quota reservations are shared via Postgres (ADR 0029); with memory storage they are per process. Per-user rate limits are per process.
- **Code runner:** Linux x86_64 only, local/test only, self-reviewed (not independently). No microVM boundary. Desktop runs are user-initiated from finished answers only.
- **Model fallback:** only live-session answers fail over; practice review stays on the primary. The Anthropic adapter is tested against a local fake transport only; the real API was never called.
- **BYOK:** keys are stored only in the OS keyring (no file fallback; without a Secret Service on Linux the UI says so). The real keyring is exercised by unit tests through an in-memory store only. The key crosses the webview once per attach (ADR 0030). Server-side keys are lost on API restart (by design).
- **Account deletion:** resets usage counters (re-creating an account is possible); a request in flight during deletion may fail with a 5xx; provider event IDs in `billing_events` are kept (no content).
- **Rust dependency warning:** `keyring`'s Linux store pulls zbus 5 (`zvariant` etc. flagged unmaintained by RustSec; informational). Tracked in `docs/RELEASE_READINESS.md`. The desktop MSRV is now 1.88.
- **GitHub:** never called for real; the App permission page could not be checked (404). Imports cap at 300 files / 3 MB and skip anything matching `*secret*`, `.env*`, keys, etc. (conservative).
- **Billing:** Stripe never called; mock subscriptions live in one API process. Plan prices are not decided. No tax/invoicing/dunning UI. Downgrades take effect when the provider reports the status change.
- **Metrics:** without `JUGAAD_METRICS_TOKEN`, only direct loopback peers can scrape; behind a proxy a token is required.
- The pasted JD of an unsaved session lives only in that API process; after a restart, answers in that session no longer see it.
- No least-privilege database roles yet: local and CI roles are superusers (M10). The migration creates the `vector` extension, which managed Postgres may need an operator to pre-create.
- Document originals use a single-host file store. Use an encrypted volume; an S3-compatible store is future work.
- Re-embedding after an embedding-model change is lazy: old vectors are ignored (keyword ranking for those chunks). There is no bulk re-embed command.
- Budget overshoot is bounded but not zero: up to one STT metering interval (10 s of audio) past the limit, plus estimation error for cancelled answers.
- It is unverified whether OpenAI stops generating (and billing) when the client disconnects. Cancelled answers are charged an estimate.
- Semantic retrieval is verified with a deterministic test embedder and a mocked OpenAI transport only; the real embeddings API is untested.
- A real-mode session has never been driven from the desktop UI. The path is covered by backend tests with faked provider transports only.
- System audio on Windows (WASAPI loopback) and macOS (process tap, 14.6+) is implemented but **untested and never compiled**. On Linux it needs PulseAudio or `pipewire-pulse`. It captures everything played on the chosen output, including notifications; there is no per-app capture and no echo cancellation (use headphones). cpal's native PipeWire host needs libclang (not installed) and is untried.
- Screenshots live in one API process's memory: lost on restart, and not shared across processes (needs sticky sessions or a shared ephemeral store).
- Snapshot uploads are rate-limited per user (10/min, per process) plus two concurrent sanitizer processes per API process and three stored per session.
- Native screenshots exist on Linux (portal) only. On Windows and macOS the app tries the webview's `getDisplayMedia` picker (untested; WKWebView support unconfirmed); choosing a file or pasting always works.
- macOS builds require 14.2+ (cpal CoreAudio). Whether `NSAudioCaptureUsageDescription` is required for process taps is unverified.
- Installers are unsigned: Gatekeeper blocks them on macOS and SmartScreen warns on Windows. There is no auto-updater.
- **Mock interview:**
  - the review is rule-based keyword evidence, not an assessment of correctness or quality, and says so;
  - code is never run;
  - unsaved interviews live in one API process's memory (2 h idle TTL, `JUGAAD_PRACTICE_TTL_S`) and are lost on restart;
  - the question bank is small (24) and was written for this project; it has not been validated with real interviewers;
  - dictation in mock mode transcribes nothing (mock STT), so voice answers need real STT to be useful.
- The desktop's screenshot portal may save its own copy of each screenshot (for example in Pictures). Jugaad shows the path and does not delete the user's file.
- Vision answers are untested against the real API. Image token usage is provider-reported; the reservation is only a bound.
- Web CSP uses `'unsafe-inline'` for scripts; nonce-based CSP is not wired.
- No hosted sign-in UI: the OIDC verifier is tested, but there is no web or desktop login flow (needs an IdP choice).
- Shortcut customisation isn't built. Diagrams outside the safe flowchart subset are shown as source. Desktop bundle size warning (about 743 KB of JS).
- Next.js collects anonymous telemetry unless `NEXT_TELEMETRY_DISABLED=1` (documented in the README; not forced globally).

## First real live session (2026-12-09, user-run on Linux)

Authorized-live mock interview over Google Meet: real Deepgram `nova-3` + aicredits proxy (`openai/gpt-6-luna`, `anthropic/claude-haiku-5.5`). Worked end to end: system-audio transcript, question detection, answers grounded in resume and the imported GitHub repo. Problems found and fixed:

| Problem seen | Cause | Fix | Evidence |
|---|---|---|---|
| Interviewer lines appeared twice (once as "Candidate") | Laptop mic heard the speakers (no headphones) | `app/ai/echo.py`: a mic segment overlapping in time and matching words with a system-audio segment is flagged `echo_of` (contract field, Zod mirror), hidden in the desktop transcript with a count, and kept out of prompts. OS echo cancellation remains the better audio-level fix | `tests/test_live_quality.py` (both arrival orders), `TranscriptPanel.test.tsx` |
| First text 3.8–7 s | Query-embedding round trip (0.6–1.1 s) before every answer; model reasoning before text | `JUGAAD_OPENAI_REASONING_EFFORT` per-model JSON → Responses `reasoning.effort` (gpt-6-luna `none`: first text 0.5–0.75 s vs 1.2–2.0 s, measured against aicredits); embeddings left blank in local `.env` (keyword retrieval) | unit tests; probe numbers above are n≈3 each, not a baseline |
| System-design answer cut off | 1200-token cap | Code/system-design cap `max(2× length, 2400)` | unit test |
| Behavioral answer was "Not provided" ×4 | No keyword match in resume → no evidence | Background resume evidence (experience/projects, score 0, labelled as not describing the event) + STAR fill-in scaffold with [blanks]; never invents the event | unit tests |
| Mic error "no audio stream" | Raw ALSA hardware device held by PipeWire | Workaround: choose `default`/`pipewire`. Clearer error and PipeWire-first device list: **not done yet** | — |
| Dropdown text clipped in the native window | WebKitGTK select inner padding | `Select`: `py-0 leading-normal` | needs a visual check in the desktop window |

Not changed: screen-share visibility. Requests to exclude the window from capture were declined (CLAUDE.md non-negotiable; see the capability matrix "What Jugaad is not"). Known: aicredits does not report token usage for Claude models through the Responses endpoint, so those answers are budgeted on estimates.

## Presenter view (2026-12-09)

- A separate read-only Tauri window mirrors the selected question and answer in practice coaching and consented authorized-live sessions. The main session retains the controls and realtime connection. The companion has two read-only IPC permissions and holds only the latest bounded frame in memory.
- On KDE Plasma Wayland, use **Share virtual screen** in the meeting app’s picker and keep the Jugaad windows on another display. The meeting app owns the share. See [ADR 0031](adr/0031-presenter-view.md).
- Verified on Linux with desktop lint, production frontend build, 79 Vitest tests, 10 browser Playwright checks against an isolated mock API, and 40 Rust tests. The opt-in system audio test was skipped.
- **Manual** native smoke tests (2026-12-09; the harness is not in the repository, so these are not reproducible from it) ran in an isolated KDE 6.8.3 compositor with WebKitGTK on Wayland and XWayland. In each run a practice answer streamed into Presenter, was restored after closing and reopening the window, and the session ended. The companion’s attempt to call the main window’s platform command was denied. The XWayland window list also confirmed the companion closed at session end.
- Review fixes (2026-12-09): sharing instructions are platform-aware (general window/monitor guidance everywhere, KDE virtual-screen steps only when `platform_info.desktop` is `kde`); failed answers carry a bounded failure reason (`error`, ≤ 1 KiB, validated in Rust); the presenter window is a separate Vite page (`presenter.html` → `src/presenter.tsx`) whose bundle has no API/realtime client (`Markdown` now imports the API-free `runCodeContext`); build check: `/v1/sessions`, `/v1/realtime`, `session.auth`, `Authorization` absent from every script `presenter.html` loads. The desktop CSP's API sources now follow `VITE_JUGAAD_API_URL` (Vite plugin; was hard-coded to :8000). Both E2E suites now start their own API in forced mock mode on dedicated ports (desktop 8100/1520, web 8200/3200, no server reuse): before, they reused any server on :8000 and the API read the repo `.env`, so with real keys configured they ran against real providers. Tests: Rust 36 lib, desktop unit 85, desktop E2E 10/10, web E2E 8/8.
- A real meeting-app share and the Windows and macOS native companion are unverified.

## Same-display Presenter privacy (2026-12-09)

- Authorized live session setup records separate organiser approval for omitting the dedicated answer window from the physical-display share. Older sessions and requests default to false. Consent is stored in the existing JSON record. Applicable recording consent and visible capture controls are required. [ADR 0031](adr/0031-presenter-view.md#same-display-privacy-policy)
- Presenter opens with a synthetic test card. The main window redacts its answer content before the companion opens. Rust withholds real frames until the presenter confirms the audience view, and redaction requires a fresh confirmation. Loss of approval, closing Presenter or reloading the session window keeps main-window answers redacted until explicitly restored.
- Windows 10 version 2004 or newer has a checked native path. KDE Plasma Wayland uses manual compositor controls where offered. macOS, X11, other Wayland desktops and browser preview have explicit unavailable states for window exclusion. Manual answer redaction works independently. Live audience capture remains unverified.
- API checks passed for memory and PostgreSQL, including older stored consent records. The generated contracts matched and 73 contract tests passed. Desktop lint, production build, 97 desktop unit tests and 10 browser E2E tests passed, including the explicit approval round trip. The Linux Rust suite passed 47 tests and skipped the opt-in audio check. Windows API bindings type-checked in isolation. The full Windows cross-build hit the existing `aws-lc-sys` toolchain blocker.
- An isolated KDE 6.8.3 Wayland smoke run used mock data to verify the test card, removal of the main answer with the capture indicator still visible, confirmation, delivery to Presenter, redaction, deliberate restoration and session end. The harness exercised the confirmation action with synthetic content. A meeting app’s audience output was outside that run.
- On 2026-12-10, an audience-side Google Meet screenshot showed the test card and a later screenshot showed the answer. The tested share included Presenter. The KDE setting and browser capture backend were unconfirmed. Presenter now shows a standalone test card and has an explicit failed or uncertain check that keeps real answers out of both windows. An isolated KDE Wayland smoke run verified that branch with mock data, including fresh confirmation before answer delivery. Desktop lint, typecheck, 101 desktop unit tests, nine Rust Presenter tests, Rust formatting and library Clippy passed.

## Pinned private Presenter (2026-12-10)

- The user reported a successful same-display Google Meet check on their KDE setup after the earlier failed check. This is a user-reported result for that share. Each share still requires audience confirmation before answers are shown.
- Only the approved private window uses the title **Jugaad AI Private Presenter**. Windows requests always-on-top on that window at creation. The KDE Wayland flow documents how to pin the current window or save a user-managed rule matching both the application class and exact private title. The rule can apply pinning and screenshot exclusion on future opens. [ADR 0031](adr/0031-presenter-view.md#keep-private-presenter-visible-while-switching-apps)
- In isolated KDE Plasma 6.8.3, KWin reported `keepAbove=true` and `excludeFromCapture=true` on the reopened private window with the exact rule. The main window and ordinary Presenter reported both flags off. All three shared the desktop build's `jugaad-desktop` class. Private Presenter stayed above the main window when the main window took focus. KWin's per-window screenshot API returned an image before the rule and cancelled the request with zero bytes after it. The test did not exercise full-output screenshots, other screenshot tools, or Google Meet.
- Realtime events use a bounded timer fallback when animation frames stall and a microtask when the main renderer reports hidden. Pause, end, and source selection continue to use the existing consent and capture controls. An isolated KDE Wayland mock session followed three successive automatically detected questions and completed answers in Presenter while the main window’s animation callbacks were blocked. The test used the scripted interviewer and left physical audio capture off.
- The desktop production build, typecheck, lint, 106 desktop unit tests, 10 desktop browser tests, nine Rust Presenter tests, Rust formatting and library Clippy passed. Windows stacking remains unverified on hardware.

## Desktop tray and menu-bar session controls

- Ordinary Presenter minimizes the main window after opening. Private Presenter waits for successful audience confirmation. The existing main webview continues the session. **Open Jugaad** restores it and **Quit Jugaad** releases audio devices. The tray icon and menu reflect actual native audio input activity.
- The main sidebar has a desktop-only **Minimize to tray** action. Native minimize is also observed on Windows, macOS and X11. Wayland uses the sidebar action. Linux checks for a registered tray host and app icon before hiding the window, and restores it if either disappears. macOS retains its Dock entry. [ADR 0031](adr/0031-presenter-view.md#minimize-the-session-window-to-the-tray)
- Isolated KDE Wayland smoke used a simulated tray host and the real AppIndicator menu. It verified automatic hide after confirmation, a mock answer while hidden, menu restore, sidebar hide, session and redaction preservation, and restore after tray-host loss. An isolated XWayland smoke verified system minimize and tray restore of the same window. Real audio capture and Google Meet were outside these tray tests.
- Desktop production build, typecheck, lint, 113 desktop unit tests, 10 desktop browser tests, three Rust tray tests, Rust formatting and strict Clippy passed. Windows and macOS runtime tray behavior remains unverified.
- The in-app KDE window-rule guide now includes the optional exact-title **Skip switcher** rule for Private Presenter. Isolated KWin 6.8.3 reported `skipSwitcher=true` and `skipTaskbar=false` for the matching private window. Ordinary Presenter and the main window had both flags off. All 15 focused Presenter control tests, desktop lint and the production frontend build passed. [KDE setup](adr/0031-presenter-view.md#keep-private-presenter-visible-while-switching-apps)
- KDE guidance now identifies the main, ordinary and private windows by title. It covers restoring the main window to its tray after screenshot requests and reopening Private Presenter to apply its exact-title rule. The 15 Presenter control tests and desktop lint passed. [KDE setup](adr/0031-presenter-view.md#keep-private-presenter-visible-while-switching-apps)

## Presenter transcript and detection status (2026-12-10)

- Presenter frames now carry how the current question was found (automatically detected or typed, kind, follow-up), a mirror of the session's capture state (capturing or off, sources, whether automatic suggestions are on) and the newest eight transcript lines with in-progress partials last. Echo lines and blank lines are excluded, and long lines keep their newest words within 1 KiB. Rust validates the new fields with closed enums and bounds, and older frames without them still parse. Capture stays in the main window. Presenter shows its state and has no capture or session controls. [ADR 0031](adr/0031-presenter-view.md#design)
- Question detection itself was already automatic. The server's `question.detected` events become the active question and stream to Presenter, and the empty state no longer says to select a question.
- Checks: desktop typecheck, lint, Prettier, 116 desktop unit tests, 10 desktop browser tests, Rust formatting, Clippy (all targets) and 45 Rust library tests plus 5 integration tests passed. A production build confirmed the Presenter bundle (5.6 KB plus shared UI) contains no WebSocket, API path, auth header or capture code. Untested: the new layout in a real Tauri window with live audio.

## Presenter screenshots and visuals (2026-12-10)

- **Capture screen…** requests the main session’s existing screenshot dialog for an eligible, connected Presenter. The session chooses and previews one image, then **Ask about screenshot** submits an optional prompt or requests a general explanation. Presenter can open that dialog only for its current session and receives the answer via the existing feed. Screenshots still require separate consent in authorized live sessions. [ADR 0017](adr/0017-explicit-screen-snapshots.md#presenter-handoff)
- The shared answer renderer draws validated bar charts, line charts and architecture flowcharts in both windows. Large flowcharts can scroll at readable size. Model prompts specify the supported formats and ask the model to use the supplied data. Mock mode provides a fictional example for **Draw a sample chart of API requests**. [ADR 0019](adr/0019-safe-flowchart-subset.md)
- 143 desktop unit tests, the targeted browser end-to-end case, 30 API tests for model prompts and snapshots, 10 Rust Presenter tests, desktop lint and production build, Rust formatting and all-target Clippy passed. The production Presenter bundle contains the screenshot request bridge and excludes the capture, upload and realtime clients. Isolated KDE Wayland smoke verified the native Presenter handoff, preview of a synthetic PNG, explicit upload and delivery of the mock answer. It used the file chooser input. The live screenshot picker, real vision analysis and audience capture were outside this run.

## Auto theme and translucent Presenter (2026-12-10)

- Auto is the default for new desktop installs and the web interface. Existing desktop theme selections persist. Home, navigation, session setup, live coaching and Presenter use the new appearance. The session clock and minutes-left counter use a locally bundled OFL display font. Settings changes reach an open Presenter. [Design](UI_UX.md#brand-direction) · [Font notice](LICENSES.md#bundled-desktop-font)
- In isolated KDE Plasma Wayland, a native Presenter over black and white test backgrounds showed 42% of the backdrop between cards and about 6% behind the answer. Auto answer text measured 16.0:1 contrast on the black fixture and 13.6:1 on white. An X11 test without a compositor opened a solid Presenter and rendered its answer. A browser test verified solid panels in forced-colors mode. [Presenter compositing](adr/0031-presenter-view.md#presenter-background-when-pinned-over-a-meeting)
- Browser checks exercised the redesigned Home, session setup, streaming answers, charts, screenshot handoff controls, and theme synchronization. All 147 desktop and three web unit tests passed, along with 13 desktop and eight web browser tests. Visual checks used a mock session at 1280×820 and 960×640, including 200% text. Workspace typechecking, lint and both frontend builds passed. The Linux Rust suite passed 46 unit and five portal tests. The opt-in audio-hardware test was skipped. Rust formatting and all-target Clippy passed.
- macOS AppKit opacity calls were type-checked for Apple Silicon in isolation. Windows and macOS runtime visuals and a live Google Meet audience check for this build remain unverified.

## Interview practice on Home (2026-12-10)

Home now shows the payment API idempotency question from the mock interview bank with its first hint in a keyboard-accessible disclosure. Users can read the example before starting a session. Settings labels the default palette **Black and yellow** and preserves saved theme selections. Desktop lint, typechecking, the production frontend build and five targeted Playwright tests passed. The tests compare the sample with the bank, open its hint using the keyboard, check theme synchronization and run the accessibility sweep in all three themes.

## Next task

Not code on this host: the remaining release blockers need people and resources (`docs/RELEASE_READINESS.md`):
1. Push to a private GitHub repository so CI runs (native Windows/macOS compiles, containers, supply-chain job).
2. Run the hardware matrix on Windows 10/11 and macOS 14+ machines (`docs/HARDWARE_TEST_MATRIX.md`); only then change `platform.rs` statuses.
3. Provision accounts and keys into `.env` / CI secrets (names only): `JUGAAD_OPENAI_*`, `JUGAAD_DEEPGRAM_*`, `JUGAAD_BUDGET_USD_PER_DAY`, `JUGAAD_ANTHROPIC_*`, `JUGAAD_GITHUB_*`, `JUGAAD_SECRETS_KEY`, `JUGAAD_STRIPE_*` (test mode), `JUGAAD_METRICS_TOKEN`, an IdP (`JUGAAD_OIDC_*`), signing secrets (`docs/SIGNING.md`). Then run the opt-in provider tests and a real-provider SLO run to get latency and cost baselines.
4. Staging deploy (`docs/DEPLOY.md`), then repeat the tenant matrix, webhook replay (Stripe CLI) and incident drills there.
5. Independent security assessment (scope in `docs/security/SELF_ASSESSMENT.md`) and counsel review of privacy/terms per market.

Code follow-ups that do not need outside resources: client sign-in once an IdP is chosen; third-party notices file for installers; nonce-based web CSP; a `keyring-core` store over zbus 6 when available.
