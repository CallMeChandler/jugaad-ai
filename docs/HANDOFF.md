# Jugaad AI — engineering handoff

**Version:** 0.1 | **Date:** 8 December 2026 | **Status:** proposed specification, not implemented

An interview-first desktop AI copilot and practice platform, designed for commercial SaaS operation. Live assistance is available for interviews that allow it, with participant consent for audio capture. This is an original product specification, not a copy of a competitor's implementation.

## Start here

1. Extract this archive. Copy its **contents** (not the enclosing `jugaad-ai-handoff` directory) into your existing `jugaad-ai/` folder. Do not overwrite existing work without reviewing it.
2. Open a terminal in `jugaad-ai/`. If this is a new repository, run `git init`.
3. Start Claude Code (`claude`). Paste the entire `CLAUDE_CODE_PROMPT.md` into its chat, or tell it to read that file and execute it.
4. Claude should build the local demo first, then integrate providers after you supply keys through a gitignored `.env` file. Never paste secrets into prompts or commit them.
5. Review `docs/IMPLEMENTATION.md` for milestone gates and `docs/QA_SECURITY.md` for release criteria. Real desktop capture requires testing on each target OS.

| File | Purpose |
|---|---|
| `CLAUDE.md` | Persistent coding-agent guardrails and source of truth |
| `CLAUDE_CODE_PROMPT.md` | Master implementation instruction |
| `docs/PRD.md` | Product scope, user journeys and acceptance criteria |
| `docs/ARCHITECTURE.md` | Technical architecture, capture and AI pipeline |
| `docs/API_DATA.md` | Contracts, storage, billing and authorization |
| `docs/UI_UX.md` | Original interface, interaction and accessibility specification |
| `docs/IMPLEMENTATION.md` | Build milestones, dev commands and gates |
| `docs/QA_SECURITY.md` | Test strategy, privacy and production readiness |
| `docs/BUSINESS.md` | Competitor baseline, commercial model and cost controls |
| `docs/REFERENCES.md` | Official reference URLs and assumptions |

**Default decisions:** Tauri 2 + React desktop, Next.js web, FastAPI realtime backend, PostgreSQL + pgvector initially, Deepgram STT, OpenAI LLM/vision, Stripe or India-compatible billing adapter later. Linux is the first development platform; Windows/macOS are release targets. All paid services are optional in local mock mode. Exact library versions, model IDs, commercial licensing, billing availability and OS behavior must be checked during implementation.

**Scope boundary:** no stealth, process concealment, screen-capture exclusion for monitoring evasion, focus-event spoofing, covert recording, proctoring bypass or claims of undetectability. Use standard OS window-sharing choices, ordinary app visibility, explicit capture indicators and transparent permissions. Do not build an auto-typing or auto-submission mechanism. No recording by default; no live AI assistance in restricted assessments.
