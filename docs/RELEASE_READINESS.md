# Release readiness (M11)

**Verdict (2026-12-09): not ready for public release.** Everything that can be closed from code on one Linux machine has been closed. The remaining blockers need one of:
- real hardware;
- accounts and keys;
- a deployment;
- independent reviewers or counsel.

Each item below names exactly what is missing. Don't describe the product as production-ready until every row reads **Closed**.

Legend:
- **Closed:** met, with the evidence stated.
- **Closed locally:** met by code and tests here, but needs a re-run on staging.
- **Open:** a person or resource is needed.

## Release blockers (`docs/QA_SECURITY.md`)

| # | Blocker | Status | Evidence | What closes it |
|---|---|---|---|---|
| 1 | No live path without mode authorization and capture controls; no stealth; no invisibility claims | **Closed** (code), review pending | <ul><li>Consent gates (organiser permission plus participant consent, timestamped).</li><li>Restricted sessions are preparation-only.</li><li>Visible capture indicator.</li><li>Desktop E2E "authorized live requires both attestations".</li><li>Prohibited-functionality statement in `docs/security/SELF_ASSESSMENT.md`.</li></ul> | An independent reviewer confirms the absence claim. |
| 2 | No secrets in source, client bundles or logs; production mock auth disabled; critical/high vulnerabilities fixed | **Closed locally** | <ul><li>`scripts/secret_scan.py --bundles`: 401 files, 0 findings.</li><li>Log redaction test plus an end-to-end canary (`test_observability.py`).</li><li>Mock auth refused outside local/test, and production refuses mock providers (`test_config_auth.py`).</li><li>`pnpm audit`, `pip-audit`: none.</li><li>`cargo audit`: 0 vulnerabilities, plus four "unmaintained" warnings with no patched version (tracked below). The yanked `serde` 1.0.229 has been updated to 1.0.230.</li></ul> | First CI run (scans run there on every push). Re-scan the staging images. |
| 3 | Tenant separation and destructive deletion across documents, sessions, retrieval, execution and exports | **Closed locally** | <ul><li>`test_account.py::test_cross_tenant_matrix`: 21 routes, strict 404.</li><li>`test_repository.py::test_delete_user_removes_every_owned_row` on Postgres: no row for the user remains in any table with a `user_id` column.</li><li>Account export and deletion: API, web, desktop and operator script.</li><li>Retention purge and deletion-job tests.</li></ul> | Repeat the matrix on staging with real OIDC users. |
| 4 | Payment webhooks verified; duplicate and out-of-order cases pass; server-side quotas | **Closed locally** (mock + recorded fixtures) | <ul><li>`scripts/billing_replay.py`: 30 shuffled replays with duplicates converge.</li><li>Signature, tolerance and livemode tests.</li><li>Concurrent quota test (60 reservations, exactly 40 granted) on Postgres.</li></ul> | A Stripe **test-mode** account (`JUGAAD_STRIPE_*`). Replay through the Stripe CLI against staging. |
| 5 | Any advertised native capture path tested on real supported OS hardware | **Open** | Linux: rows 4–6, 8, 9 and 15 passed on one machine (`docs/HARDWARE_TEST_MATRIX.md`). Windows/macOS: never compiled or run. | A person runs the hardware matrix on Windows 10/11, macOS 14+ (arm64/x64) and a second Linux setup. Until then, advertise **Linux only**. |
| 6 | No untrusted code execution until isolation review passes; disabled by default | **Closed** for the default; **Open** for enabling | <ul><li>`JUGAAD_CODE_RUNNER` defaults to `disabled`.</li><li>`local` mode refused outside local/test.</li><li>16-check self-test.</li><li>Self-review in `docs/security/RUNNER_REVIEW.md`.</li></ul> | An independent escape-oriented review. Until then the runner stays off in every hosted environment. |
| 7 | Consent, retention, export, deletion, privacy notice and provider policy reviewed by counsel for actual markets | **Open** | <ul><li>Implemented: consent, retention, export (session and account), deletion (self-service and operator).</li><li>Draft privacy and terms pages (`/privacy`, `/terms`, marked draft).</li></ul> | Qualified counsel per market (India DPDP; GDPR where relevant; recording laws). List the named providers and their retention terms. |
| 8 | Measure SLOs and unit economics; publish the capability matrix, limitations, incident response and support procedure | **Partly closed** | <ul><li>`docs/CAPABILITIES.md`, `docs/INCIDENT_RESPONSE.md`, `docs/SUPPORT.md`.</li><li>Mock-path SLO run and 2-hour soak (below).</li></ul> | Real-provider latency and cost baselines need keys plus an approved budget (`JUGAAD_OPENAI_*`, `JUGAAD_DEEPGRAM_*`, `JUGAAD_BUDGET_USD_PER_DAY`). Unit economics need real usage (`docs/BUSINESS.md` formula). Also needed: an on-call owner, a status page and a support address. |

## M11 gate items (`docs/IMPLEMENTATION.md`)

| Item | Status |
|---|---|
| Dependency / license audit | **Closed:** `scripts/license_audit.py`, 0 denied, review items in `docs/LICENSES.md`. SBOMs are generated. A third-party notices file for installers is still open. |
| Legal / privacy | Drafts only. Counsel is needed (blocker 7). |
| Support | Procedure written. Owner, address and response times are open. |
| Security assessment | Self-assessment written (`docs/security/SELF_ASSESSMENT.md`). Independent assessment open. |
| Measured metrics | Mock path measured. Real providers open (blocker 8). |
| Signed distribution | **Open:** certificates, CI secrets and the first signed build (`docs/SIGNING.md`). |

## Measured on this host (mock providers: API/transport/storage path only)

| Run | Result |
|---|---|
| SLO run (M10): 25 sessions × 4 questions, Postgres | 100/100 answers. First text p50 102 ms, p95 213 ms. |
| Soak: 2 h, 8 concurrent users, Postgres, 1 in 10 sessions abandoned mid-answer | **Passed (run 2).** 12,219 sessions, 44,004 answers, 0 errors. First text p50 36 ms, p95 54 ms, stable across all 10-minute windows. RSS 97 → 132 MB (max 155), no growth after warm-up; live runtimes steady around 175. Run 1 failed and found a leak of abandoned not-yet-started sessions, fixed before run 2 (`docs/STATUS.md`). |

These numbers are **not** model latency, STT accuracy or provider cost. Other work, including test suites and builds, ran on the same machine during the soak.

## Accepted warnings (tracked)

**RUSTSEC-2026-0543** (`chrono`, unmaintained)
- **Source:** Tauri's own `tauri-utils` → `serde_with`. It was there before M11.
- **Nature:** informational, not a vulnerability.
- **Fix:** follow Tauri upstream.

**RUSTSEC-2026-0370/0371/0372** (`zvariant`, `zvariant_derive` and `zbus_names` 5.x, unmaintained)
- **Source:** the Linux Secret Service store used by `keyring` 4.2. The latest store crate, `zbus-secret-service-keyring-store` 1.0.1, still pins `secret-service` 5, and therefore zbus 5.
- **Nature:** informational, not a vulnerability.
- **Fix:** move to a store built on zbus 6 when one is released, or implement a `keyring-core` store over `secret-service` 6.
