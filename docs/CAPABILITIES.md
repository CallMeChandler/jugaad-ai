# Verified capability matrix and limitations

This is the source for any public "what works" statement (release blocker 8).

A capability can only be advertised as **Verified** when the evidence column shows it was run, on the stated platform. **Built, unverified** means the code exists and passes tests against fakes or mocks, but has never run against the real dependency. Nothing in the other two states may be marketed as working.

Last updated 2026-12-09. Evidence lives in `docs/STATUS.md` and `docs/HARDWARE_TEST_MATRIX.md`.

| Capability | State | Evidence / limits |
|---|---|---|
| Practice session: typed questions, streamed coaching, stop, regenerate, styles | **Verified (mock AI)** | Desktop E2E. Real models: built, unverified. |
| Mock interviewer: question bank, hints, rubric review, export | **Verified (rule-based)** | Desktop E2E. No AI grading in mock mode. |
| Answers grounded in your resume/notes, with citations | **Verified (mock AI, local retrieval)** | API tests. Real embeddings: built, unverified. |
| Microphone capture → transcription | Linux capture **Verified** on one machine; transcription **built, unverified** | Rows 4–6 of the hardware matrix. Deepgram tested only against a fake server. |
| System-audio capture (authorized live sessions) | Linux **Partial** | Test tone on a private null sink. Not tried in a real GUI session. |
| Windows and macOS capture | **Built, unverified** | Never compiled or run on those OSes. |
| Screenshots you choose and preview | Linux **Partial** | Tested via a fake portal on a private bus. File/paste works everywhere. |
| Live sessions with consent and organiser permission | **Verified (gating)** | E2E checks both attestations. Restricted assessments are preparation-only. |
| Presenter view for practice and authorized live coaching | **Verified on Linux (mock session, manual)** | Automated unit/component tests; Wayland and XWayland companion smoke tests were run manually (harness not in the repository). KDE virtual screen sharing uses the meeting app’s picker. Real meeting-app capture and the Windows and macOS companion are unverified. |
| Same-display Presenter privacy for separately authorized live sessions | **Built, audience capture unverified** | Windows uses native window affinity on supported releases. KDE Plasma Wayland uses a user-controlled compositor setting. Real answers stay redacted until the presenter checks the audience feed with a synthetic card. [Platform limits](adr/0031-presenter-view.md#verify-a-physical-display-share) |
| Session history, saving opt-in, retention, export, delete | **Verified** | API tests on memory and Postgres; web and desktop UI. |
| Whole-account export and deletion | **Verified** | `test_account.py`, the repository test on Postgres, web E2E. |
| Code runs in a sandbox (Python, JS, C++, Java) | **Verified on this Linux host, local/test only** | 16-check isolation self-test; 21 runner tests. **Not offered in hosted environments** until independently reviewed. Linux x86_64 only. |
| Read-only GitHub import with line-level citations | **Verified (mock GitHub)** | Real GitHub App: built, unverified. |
| Provider fallback with visible switch | **Verified (fake transport)** | Real Anthropic API never called. |
| Your own API key (OS keyring) | Keyring logic **Verified (unit tests)**; real keyring **unverified** | Real OS keyrings not exercised by automated tests. |
| Plans, quotas, usage meters | **Verified (mock billing)** | Stripe test mode: built, unverified. No real prices decided. |
| Web dashboard | **Verified** | Web E2E, axe WCAG 2.1 AA. |
| Accessibility (keyboard, 200% text, reduced motion, both themes) | **Verified (automated)** | axe sweeps. No screen-reader user testing yet. |
| Signed installers / auto-update | **Not available** | `docs/SIGNING.md` is a plan only. |
| Hosted service | **Not available** | Never deployed. |

## Standing limitations (publish alongside any release)

**What Jugaad is not**
- Jugaad uses ordinary desktop windows and visible capture controls. Same-display privacy applies to the dedicated Presenter window under the approved rules. [Same-display privacy policy](adr/0031-presenter-view.md#same-display-privacy-policy)
- No automatic typing, submission or code execution. Code runs only when you press Run.

**AI behaviour**
- AI answers can be wrong.
- Mock mode answers come from fixtures and are labelled MOCK.
- Speaker identity for system audio is "unknown" (ADR 0007).
- Indian-accent and Hinglish quality is unmeasured (no real STT run).

**Limits and quotas**
- Usage limits are per plan. Rate limits are enforced per server process.
- Deleting and re-creating an account resets usage counters.

**Data handling**
- Your own API key is sent to the server for the session in which you use it, and dropped when that session ends.
