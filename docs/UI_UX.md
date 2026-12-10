# UI / UX design specification

## Brand direction

Name: **jugaad.ai** (working brand; domain/trademark availability unverified). Personality: sharp, calm, inventive, not gimmicky. Original visual identity: a lowercase wordmark and simple interlocking bracket/spark mark; no competitor assets. Use dark-first charcoal with warm lime accent, light theme supported. No fake metrics, testimonials, or claims of guaranteed interview success.

| Token | Dark | Light |
|---|---|---|
| Background | #101215 | #F7F8F5 |
| Surface | #191D22 | #FFFFFF |
| Raised surface | #23282F | #EFF1ED |
| Text | #F4F6F2 | #172019 |
| Muted text | #A7B0B5 | #55615A |
| Border | #30373D | #D9DED8 |
| Accent | #B8F26D | #39720B |
| Error | #FF8585 | #AE2323 |

Typography: system sans or licensed Inter/Geist, monospace for code; 14–16 px body, 12–13 px metadata, 20–28 px headings. 8 px spacing grid; 12 px panel radius; shadows restrained. Confirm WCAG contrast and do not rely on color alone. Use 120–200 ms transitions; reduced-motion setting disables decorative animations.

## Desktop information architecture

Sidebar: Home, New session, Practice, Knowledge, History, Settings. Footer: account/plan and usage. Main: dashboard shows action cards (Start mock, Start authorized live, Add resume), recent sessions, device test, onboarding checklist. Empty, loading, offline and failed states must be real.

### Session configuration

Role/company/JD, profile docs, question mode, language, preferred answer length, code language, input source and save transcript switch (off by default). Practice and authorized live separate. Authorized live requires permission/consent confirmation before start; device test includes live meter and source selector. Screen snapshot is manual with preview and cancel. No consent dark patterns.

### Active session

```text
┌ JUGAAD AI • Practice / Authorized live • CAPTURE ON ─ 12:42 ─ Pause ─ End ┐
│ Transcript                       │ Coaching                             │
│ Interviewer / source  12:40      │ Current question                       │
│ How would you design a cache?    │ [Quick] [Detailed] [Code] [STAR]      │
│ Candidate / mic      12:41       │ Start with workload and TTL...        │
│ ...                              │ Expand: tradeoffs / evidence           │
│                                  │ [Ask follow-up] [Stop generation]      │
├ Input device • Connection • Usage┴───────────────────────────────────────┤
│ Type a question...               [Select screenshot] [Ask]               │
└──────────────────────────────────────────────────────────────────────────┘
```

Resizable split view, collapse transcript, auto-scroll only when user is near bottom, visible new-content indicator. Interim transcript muted with 'draft' label; final text clearly differentiated. Answer first line is concise; render markdown/code safely, copy button, source chips and expand/collapse. Model switch appears in settings; provider outage is readable. Always-on-top ordinary floating window is optional, visibly labeled, respects OS capture behavior and normal window/task listings; never hide it from monitoring. Shortcuts customizable and visible in app, conflict detection, no keylogging or synthetic input into other apps. Screen preview before sending; user explicitly selects allowed content; disclose that whole-screen sharing includes app windows under normal OS behavior.

### Practice and review

Question queue, timer, candidate answer area, optional hint ladder, code editor and report. Review shows rubric dimensions, evidence-backed feedback, missed concepts, suggested drills, and uncertainty. No confidence/psychological inference. Session history filter/search, opt-in persistence and explicit delete/export.

### Knowledge and web dashboard

Resume/JD/doc library with parsing progress, page provenance, delete, selected-source controls. Web pages: landing, pricing (no speculative prices shown as final), authentication, dashboard, session history, knowledge, account/privacy, billing, support. Responsive layout, no desktop capture UI on web until supported. Link desktop installers only when verified release artifacts exist.

## Accessibility and interaction requirements

Keyboard-first focus order, visible focus rings, semantic headings/controls, live regions for errors and answer status (do not announce every token), selectable text, readable code contrast, font scaling, screen reader labels. Confirm destructive deletion with clear scope. Handle permissions denied, mic unplugged, reconnect, provider quota exhausted, no evidence, no screen permission and failed ingestion with actionable messages. Use fixture-driven screenshots during development; avoid invented user reviews.
