# ADR 0020 — Deterministic mock interviewer with a rule-based, evidence-quoting review

Status: accepted (2026-12-08)

## Context
M7 needs a mock interviewer with a question bank, hints and a rubric review. PRD P11/P19 and UI_UX "Practice and review" set the requirements:
- configurable difficulty, question count, interviewer style and text or voice answers;
- optional hints before full solutions;
- a review with rubric dimensions, evidence-backed feedback, missed concepts, drills and uncertainty;
- no confidence, emotion or personality inference.

The M7 exit gate is "no fabricated evidence".

Model-written feedback would have three problems here:
- it can paraphrase or invent quotes;
- it costs money on every review;
- it would not run offline, while mock mode is the default.

## Decision
- **Question bank v2** (`fixtures/questions/bank.json`) is original content: 24 questions across 4 tracks, 5 kinds and 3 difficulties. Each rubric dimension has:
  - a label;
  - signal phrases (a trailing `*` matches any word ending; `<number>` matches a number);
  - a follow-up probe;
  - a drill.
- **Interviewer** (`app/practice/interview.py`) is a deterministic state machine.
  - Question selection is seeded by the session ID and ordered like a real interview.
  - Shortfalls in the bank are stated, not padded.
  - Follow-ups probe the first rubric dimension with no evidence yet. Each question gets at most 1 follow-up, or 2 in the challenging style.
  - The hint ladder is the bank's hints, then the rubric checklist. Revealing the checklist before answering is recorded and noted in the review.
  - It never writes or suggests answers. Mock-interview sessions refuse `question.ask`, snapshots and the scripted dialogue (`mock_interview_no_coaching`, mic-only start).
- **Review** (`app/practice/review.py`, `generator: "rules"`, `model_id: null`) reports only facts derived from the candidate's submitted text and server timestamps:
  - per-dimension `observed` / `not_observed` / `not_assessed`;
  - up to 2 quotes per dimension;
  - time against the guide, hints used, word count, filler words;
  - pace, for voice answers only, from client-reported transcript timing.
- Every quote is an exact substring of a submitted part. A property test over the whole bank enforces this, and the desktop test checks it again.
- The review states its own limits: phrase matching misses paraphrases and cannot judge correctness; "not observed" is not "lacks the skill"; code is never run.
- **State and retention:**
  - Interview state is the `PracticeInterviewOut` contract, held in a bounded in-memory store: TTL 2 h after the last activity (`JUGAAD_PRACTICE_TTL_S`), 1000 entries.
  - Only `save_content` sessions persist interview and review, as the `practice_reviews.payload` row. That row is tenant-scoped, covered by retention purge, and cascades on session delete.
  - `POST /v1/practice/{id}/review` is idempotent: the first call finishes the interview and stores the review; later calls return it unchanged.
- **Voice answers** are optional and desktop-only. They reuse the session's realtime connection and native mic capture after explicit per-session mic consent. The transcript is shown as a draft; nothing enters the answer until the candidate clicks "Insert". In mock mode, speech is not transcribed and a labelled placeholder appears instead.

## Consequences
- Reviews are free, offline, reproducible and auditable. They are also shallow: a fluent wrong answer that uses the right words is marked "observed". The UI and the export say so.
- An optional model-assisted review (real mode, budgeted, with quotes re-verified against the candidate's text before display) is deferred. It would need its own ADR and evaluation set.
- Bank changes alter selection and rubric. `rubric_version` and `bank_version` are stored with each interview. The generated contract fixture (`packages/contracts/fixtures/practice.v1.json`) catches drift.
