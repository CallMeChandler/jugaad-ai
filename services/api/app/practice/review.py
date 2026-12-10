"""Rule-based practice review.

Facts only: which rubric dimensions have matching phrases in the candidate's own
words (with exact quotes), time used, hints used, word and filler counts and an
approximate pace for voice answers. No scores of quality, confidence, emotion or
personality, and no model-generated feedback.
"""

from __future__ import annotations

from datetime import datetime

from app.contracts.common import ProviderMode, QuestionKind
from app.contracts.practice import (
    RUBRIC_VERSION,
    DimensionResult,
    Evidence,
    FillerStats,
    PracticeInterviewOut,
    PracticeQuestionOut,
    PracticeReviewOut,
    ReviewQuestion,
    ReviewSummary,
)
from app.practice.interview import answer_texts, bank_question
from app.practice.signals import filler_counts, find_hits, quote_for, word_count

MAX_EVIDENCE = 2
MAX_STUDY_PLAN = 8
SHORT_ANSWER_WORDS = 25
MIN_PACE_MS = 5_000

BASE_UNCERTAINTY = (
    "This review is rule-based: it looks for specific phrases in your own words. It can "
    "miss ideas you expressed differently and cannot judge whether a statement is correct.",
    "'Not observed' means no matching phrase was found, not that you lack the skill.",
    "Filler counts are a plain word match; words such as 'basically' can be meaningful in context.",
    "No confidence, emotion or personality inference is made.",
)


def _round(value: float) -> float:
    return round(value, 1)


def _filler(texts: list[str], words: int) -> FillerStats:
    terms: dict[str, int] = {}
    for text in texts:
        for term, n in filler_counts(text).items():
            terms[term] = terms.get(term, 0) + n
    total = sum(terms.values())
    return FillerStats(
        total=total,
        per_100_words=_round(total * 100 / words) if words else None,
        terms=dict(sorted(terms.items())),
    )


def _voice_pace(q: PracticeQuestionOut) -> tuple[int, int]:
    """(words, speaking ms) over voice parts that reported speech timing."""
    words = 0
    ms = 0
    parts = [q.answer] + [fu.answer for fu in q.follow_ups]
    for part in parts:
        if part is not None and part.input == "voice" and part.speaking_ms:
            words += word_count(part.text)
            ms += part.speaking_ms
    return words, ms


def _fmt_duration(seconds: int) -> str:
    m, s = divmod(seconds, 60)
    return f"{m}m {s:02d}s" if m else f"{s}s"


def review_question(q: PracticeQuestionOut) -> ReviewQuestion:
    bank_q = bank_question(q.bank_id)
    parts = answer_texts(q)
    prose = [text for _, text, is_code in parts if not is_code]
    words = sum(word_count(t) for t in prose)
    assessed = q.answer is not None
    dimensions: list[DimensionResult] = []
    for dim in bank_q.rubric:
        if not assessed:
            dimensions.append(DimensionResult(id=dim.id, label=dim.label, status="not_assessed"))
            continue
        evidence: list[Evidence] = []
        seen: set[str] = set()
        for part_name, text, is_code in parts:
            for hit in find_hits(text, dim.signals):
                quote = quote_for(text, hit, line_mode=is_code)
                if quote and quote not in seen:
                    seen.add(quote)
                    evidence.append(Evidence(part=part_name, quote=quote, signal=hit.signal))
                if len(evidence) >= MAX_EVIDENCE:
                    break
            if len(evidence) >= MAX_EVIDENCE:
                break
        dimensions.append(
            DimensionResult(
                id=dim.id,
                label=dim.label,
                status="observed" if evidence else "not_observed",
                evidence=evidence,
            )
        )
    missed_ids = {d.id for d in dimensions if d.status == "not_observed"}
    missed = [d.label for d in bank_q.rubric if d.id in missed_ids]
    if assessed:
        drills = [d.drill for d in bank_q.rubric if d.id in missed_ids]
    else:
        drills = [f"Try this question again: {bank_q.text}"]
    time_used = (
        int((q.completed_at - q.asked_at).total_seconds())
        if q.asked_at is not None and q.completed_at is not None
        else None
    )
    over_time = bool(q.time_limit_s and time_used is not None and time_used > q.time_limit_s)
    voice_words, voice_ms = _voice_pace(q)
    pace = _round(voice_words * 60_000 / voice_ms) if voice_ms >= MIN_PACE_MS else None

    notes: list[str] = []
    if q.status == "skipped":
        notes.append("Skipped: there was no answer to assess.")
    elif q.status == "not_reached":
        notes.append("Not reached before the interview ended.")
    if assessed and words < SHORT_ANSWER_WORDS and not any(is_code for _, _, is_code in parts):
        notes.append(f"Short answer ({words} words): there was little text to assess.")
    if q.hints_revealed:
        notes.append(f"Used {len(q.hints_revealed)} of {q.hints_total} hints.")
    if q.checklist_before_answer:
        notes.append(
            "The rubric checklist was shown before answering, so coverage may reflect "
            "the checklist."
        )
    unanswered = sum(1 for fu in q.follow_ups if fu.answer is None)
    if unanswered:
        notes.append(f"{unanswered} follow-up question(s) were not answered.")
    if over_time and time_used is not None and q.time_limit_s:
        notes.append(
            f"Took {_fmt_duration(time_used)} against a {_fmt_duration(q.time_limit_s)} guide."
        )
    if q.kind == QuestionKind.CODING and assessed:
        notes.append("Code was not run; correctness was not checked.")

    return ReviewQuestion(
        index=q.index,
        bank_id=q.bank_id,
        kind=q.kind,
        text=q.text,
        status=q.status,
        time_used_s=time_used,
        time_limit_s=q.time_limit_s,
        over_time=over_time,
        word_count=words,
        hints_used=len(q.hints_revealed),
        hints_total=q.hints_total,
        checklist_before_answer=q.checklist_before_answer,
        follow_ups_asked=len(q.follow_ups),
        filler=_filler(prose, words),
        pace_wpm=pace,
        dimensions=dimensions,
        missed=missed,
        drills=drills,
        notes=notes,
    )


def build_review(
    interview: PracticeInterviewOut, provider_mode: ProviderMode, now: datetime
) -> PracticeReviewOut:
    if interview.status != "finished":
        raise ValueError("interview must be finished before review")
    questions = [review_question(q) for q in interview.questions]
    total_words = sum(r.word_count for r in questions)
    filler_total = sum(r.filler.total for r in questions)
    voice = [_voice_pace(q) for q in interview.questions]
    voice_words = sum(w for w, _ in voice)
    voice_ms = sum(ms for _, ms in voice)
    plan: list[str] = []
    for r in questions:
        for drill in r.drills:
            if drill not in plan:
                plan.append(drill)
    if not plan:
        plan.append(
            "Every rubric point had matching evidence. Try a harder difficulty or the "
            "challenging interviewer style next."
        )
    uncertainty = list(BASE_UNCERTAINTY)
    if any(q.kind == QuestionKind.CODING and q.answer is not None for q in interview.questions):
        uncertainty.append("Code was not executed, so its correctness is not assessed.")
    if voice_ms:
        uncertainty.append(
            "Pace is approximate: it uses speech timing from the transcript and the text "
            "you submitted after any edits."
        )
    summary = ReviewSummary(
        questions_total=len(questions),
        answered=sum(1 for r in questions if r.status == "answered"),
        skipped=sum(1 for r in questions if r.status == "skipped"),
        not_reached=sum(1 for r in questions if r.status == "not_reached"),
        dimensions_observed=sum(
            1 for r in questions for d in r.dimensions if d.status == "observed"
        ),
        dimensions_assessed=sum(
            1 for r in questions for d in r.dimensions if d.status != "not_assessed"
        ),
        hints_used=sum(r.hints_used for r in questions),
        follow_ups_asked=sum(r.follow_ups_asked for r in questions),
        total_words=total_words,
        filler_per_100_words=_round(filler_total * 100 / total_words) if total_words else None,
        pace_wpm=_round(voice_words * 60_000 / voice_ms) if voice_ms >= MIN_PACE_MS else None,
    )
    return PracticeReviewOut(
        session_id=interview.session_id,
        rubric_version=RUBRIC_VERSION,
        generator="rules",
        model_id=None,
        provider_mode=provider_mode,
        created_at=now,
        summary=summary,
        questions=questions,
        study_plan=plan[:MAX_STUDY_PLAN],
        uncertainty=uncertainty,
    )


def render_markdown(interview: PracticeInterviewOut, review: PracticeReviewOut | None) -> str:
    """Plain Markdown report. Candidate text is quoted as-is inside block quotes/fences."""
    lines = [
        "# Jugaad practice interview",
        "",
        f"- Track: {interview.config.track}",
        f"- Difficulty: {interview.config.difficulty}",
        f"- Interviewer style: {interview.config.interviewer_style}",
        f"- Started: {interview.started_at.isoformat()}",
    ]
    if interview.finished_at:
        lines.append(f"- Finished: {interview.finished_at.isoformat()}")
    lines += [f"- Rubric: {interview.rubric_version} (bank v{interview.bank_version})", ""]
    by_index = {r.index: r for r in review.questions} if review else {}
    if review:
        s = review.summary
        lines += [
            "## Summary",
            "",
            f"- Answered {s.answered} of {s.questions_total} questions"
            f" (skipped {s.skipped}, not reached {s.not_reached}).",
            f"- Rubric points with evidence: {s.dimensions_observed} of {s.dimensions_assessed}"
            " assessed.",
            f"- Hints used: {s.hints_used}; follow-ups asked: {s.follow_ups_asked}.",
        ]
        if s.pace_wpm is not None:
            lines.append(f"- Approximate speaking pace: {s.pace_wpm} words per minute.")
        lines.append("")
    for q in interview.questions:
        lines += [f"## Q{q.index + 1}. {q.text}", "", f"Status: {q.status}", ""]
        for name, text, is_code in answer_texts(q):
            label = name.replace("_", " ")
            if is_code:
                lines += [f"**{label}:**", "", "```", text.replace("```", "``\u200b`"), "```", ""]
            else:
                quoted = "\n".join(f"> {line}" if line else ">" for line in text.splitlines())
                lines += [f"**{label}:**", "", quoted, ""]
        r = by_index.get(q.index)
        if r is None:
            continue
        lines += ["| Rubric point | Result |", "|---|---|"]
        for d in r.dimensions:
            result = d.status.replace("_", " ")
            if d.evidence:
                result += ": " + "; ".join(
                    '"' + e.quote.replace("|", "\\|").replace("\n", " ") + '"' for e in d.evidence
                )
            lines.append(f"| {d.label} | {result} |")
        lines.append("")
        for note in r.notes:
            lines.append(f"- {note}")
        if r.notes:
            lines.append("")
    if review:
        lines += ["## Study plan", ""] + [f"- {item}" for item in review.study_plan] + [""]
        lines += ["## Limits of this review", ""] + [f"- {u}" for u in review.uncertainty]
    return "\n".join(lines) + "\n"
