# Quality, security and release checks

## Testing matrix

| Layer | Tests |
|---|---|
| Rust capture | Resampling, frame ordering, timestamps, bounded buffers, permission denied, device disconnect, start/stop race, repeated sessions |
| UI | Mode gates, session lifecycle, keyboard access, resize, reduced motion, stale events, transcript edits, provider errors, no automatic persistence |
| Backend | Auth/JWKS, per-tenant queries, validation, idempotency, rate limits, cancellation, timeouts, replay, quota reconciliation |
| AI | Labeled question detection, overlapping speech, Indian-accent and noisy fixtures with rights/consent, technical jargon, follow-ups, prompt injection, evidence grounding, coding accuracy |
| RAG | File parser errors/timeouts, malformed/malicious docs, tenant filtering, deletion, evidence provenance, reindex, embedding dimension changes |
| Integration | Synthetic audio→transcript→question→answer, typed fallback, simulated disconnection, duplicate frames, provider 429/5xx, stop mid-generation |
| E2E | Practice from fresh install through review; authorized session permission and visible capture state; export/delete; web billing sandbox |
| OS | Linux PipeWire/Wayland and X11, Windows supported release, macOS supported versions on real hardware; mic/system audio/snapshot/permission lifecycle |
| Performance | 2-hour soak; CPU/RAM, p50/p95 latency, packet loss, provider concurrency and per-session cost |

Use synthetic/consented data only, no real interview recordings in test fixtures. Unit tests run offline. Provider tests tagged and opt-in; no default live API calls. Use Playwright for web and supported desktop UI harness, Vitest, pytest, cargo tests; manual OS checklist recorded separately.

## Threat model

- Tenant data leakage: explicit owner predicates, constraints and authorization at every route/event; negative cross-user tests; DB least privilege.
- Provider/API keys: secrets server-side, keyring for optional BYOK, redact environment and logs; rotation/revocation documented.
- Prompt injection: treat transcript/docs/images as untrusted data; model has no shell or account actions; safe markdown, sanitize code/diagram rendering, disable unsafe Mermaid links/HTML; do not execute model output automatically.
- Malicious uploads: allowlist MIME/magic/size, private objects, signed URLs with expiry, parser isolation and resource limits, no path traversal or remote fetch from documents.
- Malicious code: separate isolated runner, no network, read-only base, ephemeral job filesystem, non-root, enforced CPU/memory/time/process/output caps, no host mounts, Docker socket, secrets or DB credentials; ordinary containers alone are not a sufficient hostile multi-tenant boundary. Use reviewed sandbox/microVM service or disable execution. Test escape-oriented isolation controls defensively and audit before launch.
- Session hijacking: TLS, short-lived tickets, token audience/issuer checks, replay and origin checks, secure cookies for web, explicit CORS, rate limits, revoke sessions on logout.
- Audio/privacy: visible capture state, participant consent, explicit screen selection, no background persistence, device release on end/crash, review provider retention/data residency, clear consent and deletion UI. Do not record where not permitted.
- Abuse/cost: per-user and global quotas, max session duration, model token bounds, upload limits, billing ledger, anomaly monitoring without collecting content; terms prohibit restricted assessment misuse.
- Supply chain: lockfiles, SBOM, dependency/license audits, signed packages/updater, least-privilege CI and separate staging credentials.

## Release blockers

1. Require explicit live authorization and visible capture controls. For same-display Presenter privacy, require the organiser’s express approval to omit the answer window and verify each supported capture path from the audience view. Prohibit monitoring bypass and universal invisibility claims. [Same-display privacy policy](adr/0031-presenter-view.md#same-display-privacy-policy)
2. No secrets in source/client bundles/logs; production mock auth disabled; critical/high vulnerabilities reviewed and fixed before public launch.
3. Tenant separation and destructive deletion tests pass across documents, sessions, retrieval, execution and exports.
4. Payment webhooks verified, duplicate/out-of-order test cases pass, server-side quota enforced.
5. Any advertised native capture path tested on actual supported OS hardware; permission errors never bypassed.
6. No untrusted code execution until isolation review passes; feature disabled by default.
7. Consent, retention, export, deletion, privacy notice and provider policy reviewed for actual markets. Verify applicable rules (e.g. Indian DPDP framework, GDPR where relevant, local recording laws) with qualified counsel; this spec is not legal advice.
8. Measure SLOs and unit economics; publish verified capability matrix and limitations, incident response and support procedure.

## Observability

Record event timings (capture frame→STT partial, final turn→first answer token, completion), provider error/rate-limit counts, queue depth, reconnects, cost units, session duration, memory/CPU on opted-in diagnostics. Do not record transcripts, screenshots, documents, raw audio, access tokens or prompts in standard logs. Correlate using randomized request/session IDs; restrict access and configure retention. Add alert thresholds in staging after baseline; no fake dashboards.
