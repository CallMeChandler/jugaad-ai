# Product requirements document

## 1. Vision and audience

Jugaad AI helps job candidates prepare, articulate their experience and solve technical problems during mock interviews and interviews where AI assistance is explicitly permitted. Focus on software engineering, data/ML, systems and behavioral interviews first. Primary personas: students/new graduates, experienced engineers, non-native English speakers and interview coaches. Not a general meeting assistant, job board, resume-builder suite or recruiting platform in v1.

Success means fast, grounded, readable coaching, useful coding feedback, reliable audio and a smooth practice-to-review loop. Avoid promising perfect accuracy or invisibility. Never invent a candidate's achievements.

## 2. Product modes

- **Practice:** AI interviewer conducts role-based mock sessions, supports voice or text, follow-ups, optional hints, timed questions and rubric-based review.
- **Authorized live:** user confirms the interviewer/organizer allows AI assistance and participants consent to capture. Microphone/system audio, contextual suggestions and explicit screen/file analysis are available. Capture state remains visible. Stop on permission revocation. No covert recording.
- **Restricted / preparation-only:** no live capture or answer generation; offer preparation material outside the assessment. A user attestation is not independent verification of permission; enforce product boundaries and communicate this clearly.

**Same-display Presenter privacy** is an opt-in goal for authorized live sessions. The presenter can share one physical display while reading the dedicated answer window on that display when the organiser explicitly agrees to the omission and the chosen capture path supports it. See [ADR 0031](adr/0031-presenter-view.md#same-display-privacy-policy).

## 3. Prioritized feature inventory

| ID | Priority | Requirement / acceptance criterion |
|---|---|---|
| P01 | P0 | Sign in, device/session preferences, explicit capture consent, manual text-only fallback; unauthenticated mock demo works offline with fixture data. |
| P02 | P0 | Create session with role, company, job description, chosen resume, language, answer style and mode; required fields and capture permissions validated. |
| P03 | P0 | Stream mic and separately selected, consented system audio where supported; show input meters, separate source labels, device picker, permission and disconnect errors. |
| P04 | P0 | Partial/final transcripts with timestamps, speaker/source labels and editable finalized text; no duplication after reconnect; ambiguous speakers marked unknown. |
| P05 | P0 | Detect questions and follow-ups, offer manual ask and optional automatic suggestions in authorized sessions; one answer per question revision; support stop/retry and suppress chatter. |
| P06 | P0 | Stream answers with short first, expandable detail, STAR, technical, and personal formats; use verified profile facts, cite retrieved context, flag missing evidence. |
| P07 | P0 | User-selected screen/window snapshot with preview and explicit submission; analyze visible problem/code; no background screen scanning or monitoring bypass. |
| P08 | P0 | Coding support: clarify assumptions, baseline and optimized approach, code in Python/C++/Java/JS, complexity, examples, edge cases, test suggestions; explain rather than auto-submit. |
| P09 | P0 | Upload PDF, DOCX, TXT, MD and job descriptions, parse/index with progress and errors; retrieve only current user's selected material. |
| P10 | P0 | Session transcript/answer history when opted in, local draft recovery, export Markdown/JSON and deletion; content excluded from logs. |
| P11 | P0 | Mock interview with configurable difficulty, question count, interviewer style, text/audio, optional hints and report; test complete session on fixtures. |
| P12 | P0 | Responsive desktop main window and ordinary optional floating window; keyboard shortcuts, accessible font scaling, visible capture and pause/stop. |
| P13 | P1 | Code sandbox with isolated worker, no network, CPU/RAM/time limits, user-triggered runs and visible test output; disabled until isolation validated. |
| P14 | P1 | System design diagrams with editable/rendered safe Mermaid subset, requirements, tradeoffs, bottlenecks and scaling. |
| P15 | P1 | GitHub integration (read-only, explicit repo selection), evidence links to paths/commits, token revocation and reindex. |
| P16 | P1 | Behavioral question bank, STAR story builder, role/company prep from provided materials; distinguish facts from inference. |
| P17 | P1 | Model-provider abstraction, fallback, BYOK stored in OS keyring if supported, usage budgets and degraded modes. |
| P18 | P1 | Subscription/entitlement, quota, usage meter, checkout, verified idempotent webhooks and receipts. |
| P19 | P1 | Session analytics: question coverage, rubric, filler words, speaking pace when supported, uncertainty and actionable study plan. No emotion or personality inference. |
| P20 | P1 | English and Indian-accent evaluation; validate Hinglish/code-switching support per provider/model, configurable glossary. |
| P21 | P2 | Local STT/LLM opt-in with hardware capability checks, no automatic cloud fallback without consent. |
| P22 | P2 | Multi-device sync, coach-shared practice feedback with explicit authorization, additional languages. |

P0 = local alpha; P1 = commercial beta gates in addition to P0; P2 = later. Unavailable native capture features must be explicitly marked, not simulated as working.

## 4. User journeys

**First run:** install → demo or sign in → choose practice → optional resume/JD → test mic → start → transcript/question → streaming coaching → finish → optional save/export/report.

**Technical practice:** pick software role and difficulty → interviewer asks problem → candidate explains first → request hint, submit own solution or ask for walkthrough → compare approaches → optional test execution after sandbox gate → review complexity and missed edge cases.

**Authorized live:** create session → confirm permission and participants' consent → choose audio sources → preview input → start → show ongoing capture indicator → detect question and provide coaching → manually select screenshot if allowed → pause or end → save only if opted in.

**Failure:** show device/permission failure with specific fix; provider interruption shows reconnect status, manual question entry remains available where possible; no false success, no silent cloud switch.

## 5. Quality targets (engineering SLOs, not promises)

| Metric | Initial target / measurement |
|---|---|
| STT partial latency | p95 ≤ 700 ms from audio frame emission to visible partial, on defined network |
| Question-to-first-text | p95 ≤ 2.5 s from finalized question to first visible LLM text; stretch p50 ≤ 1.2 s |
| Question detection | F1 ≥ 0.85 on labeled held-out conversations; track false triggers/minute |
| Grounding | ≥ 95% of sampled profile-specific claims supported by cited profile evidence; no fabricated experiences in golden tests |
| Coding | Track executable correctness on original/licensed practice problems; aim ≥ 80% on selected baseline set, report sample and models |
| Stability | 2-hour scripted session without crash; reconnect within 10 s of network restoration when provider permits |
| Privacy | zero audio persistence by default; all content access tenant-scoped; deletion verified |
| Accessibility | keyboard-only flows, contrast and reduced-motion checks; 200% text zoom on main UI |

Baseline metrics require real provider tests and per-OS hardware; document CPU, network, provider, region and model. Not marketing claims.

## 6. Release definition

Alpha: local demo plus functional text/mic practice and authorized live path with one cloud STT/LLM on development OS, documented limitations. Beta: validated system audio/snapshot support on each advertised OS, accounts, metering, billing, security review, support/deletion workflow, signed distribution where applicable. Public launch only after independent privacy/legal review for target markets and verified cost/performance. No release with placeholder functionality marketed as complete.
