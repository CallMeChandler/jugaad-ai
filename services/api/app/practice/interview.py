"""Mock interview state machine (deterministic, offline, provider-free).

The simulated interviewer asks questions from the original practice bank, offers a
progressive hint ladder (hints, then the rubric checklist) and asks follow-ups that
probe rubric dimensions it found no evidence for. It never writes answers for the
candidate.
"""

from __future__ import annotations

import random
from datetime import datetime
from functools import lru_cache
from uuid import UUID

from app.contracts.common import QuestionKind
from app.contracts.practice import (
    RUBRIC_VERSION,
    AnswerPart,
    FollowUp,
    InterviewerStyle,
    InterviewerTurn,
    PracticeAnswerIn,
    PracticeConfig,
    PracticeInterviewOut,
    PracticeQuestionOut,
)
from app.errors import ApiError
from app.fixtures import BankQuestion, RubricDimension, bank_tracks, bank_version, question_bank
from app.practice.signals import find_hits

KIND_ORDER: dict[str, int] = {
    QuestionKind.PERSONAL: 0,
    QuestionKind.BEHAVIORAL: 1,
    QuestionKind.TECHNICAL: 2,
    QuestionKind.CODING: 3,
    QuestionKind.SYSTEM_DESIGN: 4,
}
BASE_TIME_LIMIT_S: dict[str, int] = {
    QuestionKind.PERSONAL: 180,
    QuestionKind.BEHAVIORAL: 300,
    QuestionKind.TECHNICAL: 300,
    QuestionKind.CODING: 900,
    QuestionKind.SYSTEM_DESIGN: 1200,
}
MAX_FOLLOW_UPS: dict[InterviewerStyle, int] = {"supportive": 1, "neutral": 1, "challenging": 2}
DIFFICULTY_RANK = {"easy": 0, "medium": 1, "hard": 2}


@lru_cache(maxsize=1)
def _bank_by_id() -> dict[str, BankQuestion]:
    return {q.id: q for q in question_bank()}


def bank_question(bank_id: str) -> BankQuestion:
    q = _bank_by_id().get(bank_id)
    if q is None:
        raise ApiError(409, "bank_changed", "This interview's question is no longer in the bank.")
    return q


def time_limit_s(q: BankQuestion) -> int:
    base = BASE_TIME_LIMIT_S.get(q.kind, 300)
    return base * 3 // 2 if q.difficulty == "hard" else base


def select_questions(
    config: PracticeConfig, seed: int, bank: tuple[BankQuestion, ...] | None = None
) -> tuple[list[BankQuestion], list[str]]:
    """Deterministic for a given (config, seed); ordered like a real interview."""
    bank = bank if bank is not None else question_bank()
    kinds = {k.value for k in config.kinds}
    pool = sorted(
        (q for q in bank if config.track in q.roles and q.kind in kinds), key=lambda q: q.id
    )
    rng = random.Random(seed)
    notes: list[str] = []
    if config.difficulty == "mixed":
        rng.shuffle(pool)
        chosen = pool[: config.question_count]
    else:
        wanted = DIFFICULTY_RANK[config.difficulty]
        exact = [q for q in pool if q.difficulty == config.difficulty]
        others = [q for q in pool if q.difficulty != config.difficulty]
        rng.shuffle(exact)
        rng.shuffle(others)
        others.sort(key=lambda q: abs(DIFFICULTY_RANK[q.difficulty] - wanted))
        chosen = exact[: config.question_count]
        if len(chosen) < config.question_count and others:
            extra = others[: config.question_count - len(chosen)]
            chosen += extra
            notes.append(
                f"Only {len(exact)} {config.difficulty} question(s) match this track and "
                f"question types; {len(extra)} from other difficulties were added."
            )
    if len(chosen) < config.question_count:
        notes.append(
            f"The practice bank has {len(chosen)} question(s) for this track and question "
            f"types, fewer than the {config.question_count} requested."
        )
    order = {q.id: i for i, q in enumerate(chosen)}
    chosen.sort(key=lambda q: (KIND_ORDER.get(q.kind, 9), order[q.id]))
    return chosen, notes


def _intro(config: PracticeConfig, count: int) -> str:
    role = bank_tracks().get(config.track, config.track)
    head = {
        "supportive": (
            f"Hi, thanks for joining. This is a {count}-question practice interview "
            f"for a {role} role. Take your time and think out loud."
        ),
        "neutral": f"This is a {count}-question practice interview for a {role} role.",
        "challenging": (
            f"This is a {count}-question practice interview for a {role} role. "
            "I will press on gaps in your answers, as a demanding interviewer might."
        ),
    }[config.interviewer_style]
    hints = " Hints are available if you get stuck." if config.hints_enabled else ""
    return (
        f"{head}{hints} I am a simulated interviewer: questions come from Jugaad's original "
        "practice bank, and follow-ups are chosen by fixed rules, not by an AI model."
    )


def _question_turn(style: InterviewerStyle, index: int, text: str) -> str:
    if index == 0:
        lead = {"supportive": "Let's start with this one: ", "neutral": "", "challenging": ""}
    else:
        lead = {"supportive": "Next question: ", "neutral": "Next: ", "challenging": "Next: "}
    return lead[style] + text


def _follow_up_turn(style: InterviewerStyle, probe: str) -> str:
    lead = {
        "supportive": "Thanks. One follow-up: ",
        "neutral": "Follow-up: ",
        "challenging": "Let me push on that. ",
    }
    return lead[style] + probe


def new_interview(session_id: UUID, config: PracticeConfig, now: datetime) -> PracticeInterviewOut:
    chosen, notes = select_questions(config, seed=session_id.int)
    if not chosen:
        raise ApiError(
            422,
            "no_matching_questions",
            "No practice questions match this track and question types. Choose more types.",
        )
    questions = [
        PracticeQuestionOut(
            index=i,
            bank_id=q.id,
            kind=QuestionKind(q.kind),
            difficulty=q.difficulty,  # validated by the model
            text=q.text,
            time_limit_s=time_limit_s(q) if config.time_limits else None,
            status="pending",
            hints_total=len(q.hints) if config.hints_enabled else 0,
        )
        for i, q in enumerate(chosen)
    ]
    interview = PracticeInterviewOut(
        session_id=session_id,
        rubric_version=RUBRIC_VERSION,
        bank_version=bank_version(),
        config=config,
        status="in_progress",
        current_index=None,
        started_at=now,
        notes=notes,
        questions=questions,
        turns=[
            InterviewerTurn(kind="intro", question_index=None, text=_intro(config, len(chosen)))
        ],
    )
    _activate(interview, 0, now)
    return interview


def _activate(interview: PracticeInterviewOut, index: int, now: datetime) -> None:
    q = interview.questions[index]
    q.status = "active"
    q.asked_at = now
    interview.current_index = index
    interview.turns.append(
        InterviewerTurn(
            kind="question",
            question_index=index,
            text=_question_turn(interview.config.interviewer_style, index, q.text),
        )
    )


def _current(interview: PracticeInterviewOut, question_index: int) -> PracticeQuestionOut:
    if interview.status != "in_progress" or interview.current_index is None:
        raise ApiError(409, "interview_finished", "This practice interview has finished.")
    if question_index != interview.current_index:
        raise ApiError(
            409,
            "out_of_order",
            "That question is not the current one. Reload the interview and try again.",
        )
    return interview.questions[question_index]


def answer_texts(q: PracticeQuestionOut) -> list[tuple[str, str, bool]]:
    """(part name, text, is_code) for every submitted part of a question."""
    parts: list[tuple[str, str, bool]] = []
    if q.answer is not None:
        if q.answer.text:
            parts.append(("answer", q.answer.text, False))
        if q.answer.code:
            parts.append(("code", q.answer.code, True))
    for i, fu in enumerate(q.follow_ups, start=1):
        if fu.answer is not None:
            if fu.answer.text:
                parts.append((f"follow_up_{i}", fu.answer.text, False))
            if fu.answer.code:
                parts.append((f"follow_up_{i}_code", fu.answer.code, True))
    return parts


def dimension_observed(q: PracticeQuestionOut, dim: RubricDimension) -> bool:
    return any(find_hits(text, dim.signals) for _, text, _ in answer_texts(q))


def _next_probe(interview: PracticeInterviewOut, q: PracticeQuestionOut) -> RubricDimension | None:
    config = interview.config
    if not config.follow_ups or len(q.follow_ups) >= MAX_FOLLOW_UPS[config.interviewer_style]:
        return None
    probed = {fu.dimension_id for fu in q.follow_ups}
    for dim in bank_question(q.bank_id).rubric:
        if dim.id not in probed and not dimension_observed(q, dim):
            return dim
    return None


def submit_answer(interview: PracticeInterviewOut, body: PracticeAnswerIn, now: datetime) -> None:
    q = _current(interview, body.question_index)
    code = body.code.rstrip() if body.code and body.code.strip() else None
    part = AnswerPart(
        text=body.text.strip(),
        code=code,
        input=body.input,
        speaking_ms=body.speaking_ms,
        submitted_at=now,
    )
    if q.status == "active":
        if body.part != 0:
            raise ApiError(409, "out_of_order", "Answer the main question first.")
        q.answer = part
    elif q.status == "follow_up":
        pending = q.follow_ups[-1] if q.follow_ups else None
        if pending is None or pending.answer is not None or body.part != len(q.follow_ups):
            raise ApiError(409, "out_of_order", "That follow-up is not the current one.")
        pending.answer = part
    else:  # pragma: no cover - _current only returns active/follow_up questions
        raise ApiError(409, "out_of_order", "That question is not open.")
    probe = _next_probe(interview, q)
    if probe is not None:
        q.follow_ups.append(FollowUp(text=probe.probe, dimension_id=probe.id))
        q.status = "follow_up"
        interview.turns.append(
            InterviewerTurn(
                kind="follow_up",
                question_index=q.index,
                text=_follow_up_turn(interview.config.interviewer_style, probe.probe),
            )
        )
        return
    _complete(interview, q, now)


def skip(interview: PracticeInterviewOut, question_index: int, now: datetime) -> None:
    """Skip the current question, or the pending follow-up of an answered question."""
    q = _current(interview, question_index)
    _complete(interview, q, now)


def reveal_hint(interview: PracticeInterviewOut, question_index: int) -> None:
    if not interview.config.hints_enabled:
        raise ApiError(409, "hints_disabled", "Hints are turned off for this interview.")
    q = _current(interview, question_index)
    bank_q = bank_question(q.bank_id)
    if len(q.hints_revealed) < len(bank_q.hints):
        q.hints_revealed.append(bank_q.hints[len(q.hints_revealed)])
        return
    if q.checklist is None:
        q.checklist = [d.label for d in bank_q.rubric]
        q.checklist_before_answer = q.answer is None
        return
    raise ApiError(409, "no_more_hints", "All hints for this question are already shown.")


def _complete(interview: PracticeInterviewOut, q: PracticeQuestionOut, now: datetime) -> None:
    q.status = "answered" if q.answer is not None else "skipped"
    q.completed_at = now
    nxt = q.index + 1
    if nxt < len(interview.questions):
        _activate(interview, nxt, now)
    else:
        finish(interview, now)


def finish(interview: PracticeInterviewOut, now: datetime) -> None:
    """End the interview (idempotent). Open questions close; unasked ones are not reached."""
    if interview.status == "finished":
        return
    for q in interview.questions:
        if q.status in ("active", "follow_up"):
            q.status = "answered" if q.answer is not None else "skipped"
            q.completed_at = now
        elif q.status == "pending":
            q.status = "not_reached"
        if q.checklist is None:
            q.checklist = [d.label for d in bank_question(q.bank_id).rubric]
    interview.status = "finished"
    interview.current_index = None
    interview.finished_at = now
    interview.turns.append(
        InterviewerTurn(
            kind="closing",
            question_index=None,
            text=(
                "That's the end of the practice interview. Open the review to see which "
                "rubric points your answers covered, with quotes from your own words."
            ),
        )
    )


def questions_asked(interview: PracticeInterviewOut) -> int:
    return sum(1 for q in interview.questions if q.asked_at is not None)
