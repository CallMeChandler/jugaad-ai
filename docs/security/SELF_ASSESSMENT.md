# Security self-assessment (M11)

**Status:** an internal self-assessment, written by the team that built the system,
dated 2026-12-09. It is **not** the independent security assessment required before
public launch (`docs/QA_SECURITY.md`, release blocker 2/6). Its purpose is to
hand an independent reviewer a precise map of the controls, where each one is
tested, and the gaps we already know about.

Each row is one threat from the threat model in `docs/QA_SECURITY.md`.
- **Controls:** the code that enforces it.
- **Evidence:** the test or check that exercises it. All test paths are under
  `services/api/tests/` unless they say otherwise.
- **Known gaps:** what is still open.

| Threat | Controls | Evidence | Known gaps |
|---|---|---|---|
| Tenant data leakage | <ul><li>Every repository method takes `user_id` and filters on it.</li><li>Composite `(id, user_id)` foreign keys, so the database rejects links across users.</li><li>Another user's ID returns 404, so existence can't be probed.</li><li>Retrieval filters by owner.</li></ul> | <ul><li>`test_account.py::test_cross_tenant_matrix`: 21 routes, all strict 404.</li><li>`test_repository.py::test_tenant_isolation_everywhere`, on memory and Postgres.</li><li>`test_oidc.py::test_oidc_users_are_isolated`.</li></ul> | <ul><li>No database row-level security.</li><li>One database role for the whole app (least privilege not yet split per service).</li></ul> |
| Destructive deletion | <ul><li>Session, document and account deletion run in one transaction with cascades.</li><li>Stored originals are removed by retried deletion jobs.</li><li>Retention purge.</li></ul> | <ul><li>`test_repository.py::test_delete_user_removes_every_owned_row`: on Postgres, no `user_id` row is left in any table.</li><li>`test_account.py::test_delete_removes_everything_and_spares_other_tenants`.</li><li>`test_document_delete_cascades_and_removes_original`.</li><li>`test_retention_purges_only_expired_content`.</li></ul> | <ul><li>Backups don't exist yet, so backup expiry is unspecified.</li><li>Deletion inside providers (STT/LLM retention) depends on the provider's terms.</li></ul> |
| Provider / API keys | <ul><li>Secrets are backend-only `SecretStr` values.</li><li>Config errors never echo values.</li><li>Logs are redacted.</li><li>GitHub tokens use AES-GCM with an owner-bound AAD.</li><li>BYOK keys live only in session memory on the server and only in the OS keyring on the desktop.</li></ul> | <ul><li>`test_config_auth.py::test_error_message_never_contains_secret_values`.</li><li>`test_observability.py`: redaction, plus an end-to-end canary check.</li><li>`test_runs_github.py::test_secretbox_binds_owner_and_key`.</li><li>`scripts/secret_scan.py --bundles`: 0 findings.</li><li>Rust `secrets::tests`.</li></ul> | <ul><li>Key rotation for `JUGAAD_SECRETS_KEY` re-encrypts nothing; rotating it means reconnecting GitHub.</li><li>BYOK keys briefly cross the webview (ADR 0030).</li></ul> |
| Prompt injection | <ul><li>Transcripts, documents and images are passed as delimited untrusted data.</li><li>The model has no tools, shell or account actions.</li><li>Markdown is sanitized and links are inert.</li><li>Flowcharts are drawn only from a validated subset.</li><li>Nothing is executed automatically.</li></ul> | <ul><li>Injection cases in `test_ai.py` and `test_documents.py`.</li><li>Desktop `Markdown.test.tsx` and `flowchart.test.ts`.</li><li>`RunCode.test.tsx`: no run without a click.</li></ul> | <ul><li>No adversarial evaluation against real models (real mode never run).</li></ul> |
| Malicious uploads | <ul><li>MIME, magic-byte and size allowlists.</li><li>Macros and archives rejected.</li><li>Parser runs in a subprocess with resource limits.</li><li>Private object store (0700/0600 permissions).</li><li>No remote fetch.</li><li>Snapshots are re-encoded by a sanitizer process.</li></ul> | <ul><li>`test_documents.py`: macros, size, magic bytes.</li><li>`test_snapshots.py`.</li></ul> | <ul><li>Parser isolation is a process with rlimits, not a sandbox.</li></ul> |
| Malicious code (runner) | <ul><li>Separate service using bubblewrap, a systemd scope and seccomp.</li><li>No network and no host mounts.</li><li>Limits on CPU, memory, processes and output.</li><li>Refuses work until a 16-check isolation self-test passes.</li><li>Disabled by default.</li><li>`local` mode is refused outside local/test.</li></ul> | <ul><li>`services/runner` tests: 21, against the real sandbox.</li><li>`docs/security/RUNNER_REVIEW.md`.</li><li>`test_runs_github.py`.</li></ul> | <ul><li>**No independent review.**</li><li>No microVM.</li><li>Not a hostile multi-tenant boundary (by design).</li><li>Must stay disabled in any hosted environment until reviewed.</li></ul> |
| Session hijacking | <ul><li>One-use WebSocket tickets bound to the session, with a short TTL.</li><li>Origin allowlist.</li><li>OIDC checks on audience, issuer, expiry and signature.</li><li>Explicit CORS.</li><li>Rate limits.</li><li>Mock auth only on loopback in local/test.</li></ul> | <ul><li>`test_realtime.py::test_ticket_is_one_use_and_session_bound`.</li><li>`test_origin_allowlist`.</li><li>`test_oidc.py::test_bad_tokens_are_rejected`: 11 cases.</li><li>`test_config_auth.py::test_mock_auth_*`.</li></ul> | <ul><li>No client sign-in flow yet (OIDC verification only), so logout and revocation are untested.</li><li>TLS is a deployment concern (not deployed).</li></ul> |
| Audio / privacy | <ul><li>Visible capture indicator.</li><li>Consent recorded with version and timestamp.</li><li>Restricted sessions are preparation-only.</li><li>Pausing or ending releases devices.</li><li>Raw audio is never persisted.</li><li>Screen selection is explicit.</li></ul> | <ul><li>Desktop E2E: "authorized live requires both attestations".</li><li>`test_sessions.py` consent tests.</li><li>Rust engine tests.</li><li>Linux hardware rows in `docs/HARDWARE_TEST_MATRIX.md`.</li></ul> | <ul><li>Windows and macOS capture never run.</li><li>No legal review of recording laws.</li></ul> |
| Abuse / cost | <ul><li>Shared plan quotas.</li><li>Global session cap.</li><li>Per-user rate limits.</li><li>Token bounds.</li><li>Operator daily USD budget.</li><li>Billing ledger with webhook reconciliation.</li></ul> | <ul><li>`test_quota.py`: 60 concurrent reservations across two services, memory and Postgres.</li><li>`test_budget.py`.</li><li>`test_billing.py`.</li><li>`scripts/billing_replay.py`.</li></ul> | <ul><li>Rate limits are per process.</li><li>Deleting and re-creating an account resets usage.</li><li>No anomaly alerting configured (no deployment).</li></ul> |
| Supply chain | <ul><li>Lockfiles everywhere.</li><li>`pnpm audit` and `pip-audit`.</li><li>`cargo audit` (see `docs/RELEASE_READINESS.md`).</li><li>License policy plus CycloneDX SBOMs.</li><li>CI never publishes.</li><li>Signing plan.</li></ul> | <ul><li>`scripts/license_audit.py`: 0 denied.</li><li>Audits clean (STATUS).</li></ul> | <ul><li>CI has never run.</li><li>No signed builds.</li><li>No update channel.</li><li>No pinned action SHAs (tags only).</li></ul> |

## Prohibited functionality

The repository prohibits the following:
- capture exclusion for undisclosed live assistance or for proctoring and monitoring bypass;
- process disguise;
- focus-event or tab-switch spoofing;
- cursor deception;
- anti-proctoring behaviour;
- automatic typing or submission into other apps;
- capture without explicit user start, applicable consent, and a visible indicator.

The Tauri capability file grants no generic shell, filesystem, HTTP or window-management permissions. The main webview has a dedicated command that minimizes its own window to the visible tray entry. The companion cannot call that command. The tray indicates native audio activity and can restore the session controls or quit the app. [Tray behavior](../adr/0031-presenter-view.md#minimize-the-session-window-to-the-tray)

The approved same-display privacy exception is described in [ADR 0031](../adr/0031-presenter-view.md#same-display-privacy-policy). The current app uses ordinary window and display sharing.

An independent reviewer should verify this claim rather than trust it.

## Suggested scope for the independent assessment

1. **Code runner escape testing**, against `docs/security/RUNNER_REVIEW.md`.
2. **Cross-tenant and IDOR testing** on a staging deployment with OIDC.
3. **Prompt-injection evaluation** on real models, with the production prompts.
4. **Webhook and billing abuse**, using Stripe test mode.
5. **Desktop review:**
   - Tauri IPC surface: the 15 commands in `src-tauri/build.rs`;
   - the CSP;
   - updater/signing once it exists.
6. **Privacy review:** data flows to providers, retention, deletion. Counsel reviews this per market.
