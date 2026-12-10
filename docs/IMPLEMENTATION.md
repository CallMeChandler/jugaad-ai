# Implementation plan and gates

Work milestone-by-milestone, keep a running `docs/STATUS.md` with pass/fail, commands, known issues and next steps. Do not start large new modules until current vertical slice passes. Never claim a native integration passed on an OS not tested. Build a real product rather than a static dashboard.

| Stage | Deliverable | Exit gate |
|---|---|---|
| M0 | Audit folder, scaffold pnpm workspace, Tauri/Vite, Next.js, FastAPI, shared contracts, env sample, Compose, CI | Typecheck/lint/unit tests and backend health pass; lockfiles present |
| M1 | Desktop shell, settings, practice session mock, typed question → streaming fixture answer | End-to-end local demo without keys; no fake production claims |
| M2 | Linux native mic capture + device test, PCM normalization, explicit permissions, WS transport | Recorded synthetic fixture + live mic tested on available hardware; pause/stop releases device |
| M3 | Deepgram STT adapter, interim/final segments, source labels, reconnect | Fixture integration test; real provider test only with key and consent; latency metrics |
| M4 | Turn detector, OpenAI streaming, cancellation, evidence-aware prompts, text fallback | Question/answer E2E, stale deltas prevented, golden detection tests |
| M5 | Auth, Postgres migrations, document upload/parser/embedding/retrieval, opt-in history | Tenant isolation, deletion and grounding tests; authorized flow verified |
| M6 | Selected screen snapshot, screenshot preview, coding/system design formats, authorized system audio Linux spike | Capture permission/denial path tested, manual fallback; no covert capture |
| M7 | Mock interviewer, question bank, hints, rubric, export, accessibility polish | Complete mock session and review, keyboard test, no fabricated evidence |
| M8 | Windows/macOS capture adapters, packaging, native CI, signed builds plan | Real per-platform hardware test matrix; unsupported features clearly unavailable |
| M9 | Isolated code runner, read-only GitHub integration, model routing, optional BYOK | Security review before untrusted execution; GitHub revocation, model failover tests |
| M10 | Billing, quotas, web dashboard, production deploy configs, observability | Test-mode webhook replay, quota/concurrency/tenant tests, staging SLO run |
| M11 | Release readiness, dependency/licenses, legal/privacy, support, security assessment | All QA_SECURITY release blockers closed; measured metrics and signed distribution |

## Developer workflow

Recommended baseline: supported LTS Node, pnpm via Corepack or official installer, stable Rust toolchain, Python with uv, Docker/Compose. Confirm exact prerequisites in official Tauri docs for host OS; do not silently install global packages or use sudo. On Linux, determine distro dependencies and present commands if missing. Detect architecture and available toolchains first.

Implement these repo scripts (actual command names must match generated projects):

```sh
pnpm install
cp .env.example .env  # use safe placeholders; never commit .env
# local infrastructure when needed:
docker compose -f infra/compose.yml up -d postgres
# backend (from services/api):
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
# workspace root, separate terminals:
pnpm --filter @jugaad/desktop tauri dev
pnpm --filter @jugaad/web dev
pnpm lint
pnpm typecheck
pnpm test
# Rust: in apps/desktop/src-tauri
cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test
# Python: in services/api
uv run pytest
```

Local mock mode is the default, deterministic synthetic data and zero cloud calls, no real billing. Real integration opt-in, key configured server-side, cost caps and clear environment check. Docker may be unavailable; document blockers and allow in-memory fixture demo, but do not pretend migrations passed. Add seed command for synthetic account/profile/sessions only. Configure CI matrix for OS compile, formatting, contract drift, dependency scanning and tests; runtime hardware testing remains separate.

## Agent handoff after each milestone

Record changes, test commands/results, deviations/ADRs, missing keys/dependencies, open security issues and next exact command. Keep commits logical if user requests commits; do not push/deploy/create paid infrastructure without explicit authorization. No secrets in logs or generated docs. Add fixtures for reproducible tests. Provide accurate README with working scripts and demo walkthrough. Avoid scope creep into jobs, headshots or general meeting assistant.
