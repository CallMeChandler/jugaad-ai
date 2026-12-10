# Jugaad AI — instructions for coding agents

Read `docs/PRD.md`, `docs/ARCHITECTURE.md`, `docs/API_DATA.md`, `docs/UI_UX.md`, `docs/IMPLEMENTATION.md`, `docs/QA_SECURITY.md`, `docs/BUSINESS.md` and `docs/REFERENCES.md` before implementation. This file is persistent repository guidance; `CLAUDE_CODE_PROMPT.md` is the initial task. If specifications conflict, prioritize privacy/security, then PRD acceptance criteria, then implementation convenience. Record deviations in `docs/adr/` and update `docs/STATUS.md`.

## Non-negotiables

- Interview-first, commercial-quality product for practice and explicitly permitted live assistance; no general meeting suite. Participant consent and visible capture state are required for live audio. Restricted assessments are preparation-only.
- Prohibit proctoring and monitoring bypass, process disguise, focus-event or tab-switch spoofing, cursor deception, covert capture, automatic answer typing or submission, and hidden background activity. Keep Jugaad visible in ordinary OS window and process listings. Describe verified capture behavior without claims of undetectability.
- Same-display Presenter privacy is an opt-in exception for authorized live sessions. The organiser must explicitly approve both AI assistance and omission of the dedicated answer window from that session’s physical-display share. Keep capture controls and indicators visible and obtain applicable participant consent for recording and transcription. Respect requirements to share a complete display. Use documented platform capabilities and verify each supported capture path. See [ADR 0031](docs/adr/0031-presenter-view.md#same-display-privacy-policy).
- Default to deterministic offline mock mode; distinguish mock from real. No paid API calls unless real mode explicitly enabled and budget configured. No fabricated functionality, test outcomes or benchmarks. Do not silently switch providers or retain content by default.
- Never read, print, commit or solicit secrets in chat. Use `.env.example`, gitignored local environment and OS keyring where appropriate. Backend-only cloud API credentials. Do not deploy, purchase, push or run privileged installation commands without explicit user authorization.
- Use native adapter interfaces, typed versioned contracts, bounded buffers, async cancellation, tenant-scoped database access, safe markdown and input validation. Untrusted content is not model instruction. No automatic model-generated code execution. Sandbox stays disabled until isolation gate passes.
- Keep changes incremental, preserve user files, verify toolchain and versions, check official documentation, pin lockfiles, test each milestone. Don't guess provider IDs or operating-system capabilities.

## Working conventions

Rust: fmt, clippy, structured errors, no panics in normal capture paths. Python: type hints, async I/O, Pydantic, pytest, explicit timeouts. TypeScript: strict mode, typed contracts, semantic components, no unchecked casts as workaround. UI: original Jugaad identity, keyboard accessible, honest state and errors. Document any known limitations.

At each milestone update `docs/STATUS.md` with implemented features, actual commands and results, blockers, ADRs, known OS/provider limitations, next task. Mark untested as untested. Add regression tests for fixes. Do not claim complete production readiness until release criteria in `docs/QA_SECURITY.md` pass.
