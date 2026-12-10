# UI / UX design specification

## Brand direction

**jugaad.ai** uses the yellow canopy and black enamel of a Mumbai auto-rickshaw for its default **Auto** theme. Home pairs a rickshaw image with the practice entry point. The app keeps its lowercase wordmark and bracket-and-spark mark. Desktop users can also select the original Dark or Light appearance in Settings. Presenter follows the main window’s appearance preferences.

| Token | Auto | Dark | Light |
|---|---|---|---|
| Background | #0E0E0C | #101215 | #F7F8F5 |
| Surface | #191915 | #191D22 | #FFFFFF |
| Raised surface | #262620 | #23282F | #EFF1ED |
| Text | #F5F1E3 | #F4F6F2 | #172019 |
| Muted text | #B3AD98 | #A7B0B5 | #55615A |
| Border | #46453B | #30373D | #D9DED8 |
| Accent | #FFD21F | #B8F26D | #39720B |
| Text on accent | #15140C | #101215 | #FFFFFF |
| Error | #FF7A6B | #FF8585 | #AE2323 |
| Warning | #FF9F43 | #F2C46D | #8A5A00 |
| Information | #7CC4FF | #8CC8FF | #1D5FA0 |

The live session clock and plan allowance use recessed seven-segment dials in Auto. Session time includes pauses. The allowance counts audio submitted for transcription, with seconds shown in the final minute. The Start action uses a flat yellow button. Headings and answers use the system sans stack, with monospace reserved for code, shortcuts and figures. The dial font ships locally. [Font license](LICENSES.md#bundled-desktop-font)

Use icons with status labels, visible keyboard focus and plain backgrounds behind live text. At larger text sizes, navigation moves above the content when the left rail would crowd it. The layout respects the user’s reduced-motion preference and the operating system setting.

<details>
<summary>Home artwork source</summary>

The bundled [rickshaw cutout](../apps/desktop/src/assets/auto-rickshaw.webp) was generated with the built-in ImageGen tool and exported to WebP. The generation prompt was:

> Product photograph for the Home panel of an Indian interview-practice desktop app. One classic Mumbai black-and-yellow auto-rickshaw, beautifully maintained, yellow canvas canopy over a black enamel lower body, round headlamp, slim chrome trim. Entire vehicle visible in a front three-quarter view, nose points left. Confident warm studio light, sharp recognizable silhouette, authentic proportions. A clean editorial spot image, centered and tightly framed, isolated on transparent background. No text, logo, people, props, scenery, floor, or cast shadow.

</details>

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
