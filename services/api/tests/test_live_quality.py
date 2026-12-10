"""Fixes from the first real live session (2026-12-09): speaker echo, reasoning
effort, design-answer budget and behavioural answers with no matching evidence."""

from __future__ import annotations

from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.ai.answer_format import missing_evidence_notes
from app.ai.context import AnswerContext, build_messages
from app.ai.echo import is_echo
from app.ai.retrieval import background_evidence
from app.contracts.common import AnswerLength, AnswerStyle, AudioSource, QuestionKind, SessionMode
from app.contracts.events import TranscriptSegment
from app.deps import Deps
from app.providers.openai_llm import OpenAILLM
from app.storage.models import ChunkRecord
from tests.conftest import create_session, make_settings, open_realtime


def seg(source: AudioSource, text: str, start: int, end: int) -> TranscriptSegment:
    return TranscriptSegment(
        segment_id=uuid4(),
        source=source,
        speaker_label="candidate" if source == AudioSource.MIC else "unknown",
        start_ms=start,
        end_ms=end,
        revision=1,
        text=text,
    )


def ctx(style: AnswerStyle, kind: QuestionKind, **kw: object) -> AnswerContext:
    return AnswerContext(
        question="Tell me about a time you disagreed with a teammate.",
        kind=kind,
        style=style,
        mode=SessionMode.AUTHORIZED_LIVE,
        role="Software Engineer",
        company=None,
        code_language="python",
        answer_length=AnswerLength.MEDIUM,
        **kw,  # type: ignore[arg-type]
    )


# --------------------------------------------------------------------- echo


def test_echo_matches_real_session_pairs() -> None:
    # Pairs observed in the session: same words, timestamps about a second apart.
    mic = seg(
        AudioSource.MIC, "Tell me about the time you disagreed with a teammate.", 8000, 10_500
    )
    sys = seg(
        AudioSource.SYSTEM, "Tell me about the time you disagreed with the teammate.", 7900, 10_400
    )
    assert is_echo(mic, sys)
    part = seg(AudioSource.MIC, "Design a URL shortcut.", 50_000, 51_500)
    full = seg(AudioSource.SYSTEM, "Design a URL shortener.", 51_200, 52_900)
    assert is_echo(part, full)


def test_echo_rejects_different_words_far_times_and_tiny_lines() -> None:
    sys = seg(AudioSource.SYSTEM, "How does a hash map handle collisions?", 10_000, 12_000)
    assert not is_echo(
        seg(AudioSource.MIC, "I would use separate chaining here.", 10_500, 12_500), sys
    )
    assert not is_echo(
        seg(AudioSource.MIC, "How does a hash map handle collisions?", 60_000, 62_000), sys
    )
    assert not is_echo(
        seg(AudioSource.MIC, "Okay.", 10_000, 10_400),
        seg(AudioSource.SYSTEM, "Okay.", 10_000, 10_400),
    )


def test_runtime_flags_mic_echo_in_either_order(client: TestClient) -> None:
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("ping")
    runtime = deps.manager.get(UUID(s["id"]))
    assert runtime is not None

    # Mic final first, system final later: the mic line is re-emitted as an echo.
    mic1 = seg(AudioSource.MIC, "Walk me through your Redis from scratch project.", 9000, 11_000)
    sys1 = seg(AudioSource.SYSTEM, "Walk me through your Redis from scratch project.", 9100, 11_200)
    client.portal.call(runtime._on_final, mic1)
    client.portal.call(runtime._on_final, sys1)
    updated = runtime.segments[mic1.segment_id]
    assert updated.echo_of == sys1.segment_id and updated.revision == 2

    # System final first: the mic line arrives already flagged.
    sys2 = seg(AudioSource.SYSTEM, "What did you do in your ML work?", 20_000, 21_500)
    mic2 = seg(AudioSource.MIC, "What did you do in your ML work?", 20_100, 21_700)
    client.portal.call(runtime._on_final, sys2)
    client.portal.call(runtime._on_final, mic2)
    assert runtime.segments[mic2.segment_id].echo_of == sys2.segment_id

    # The candidate's real reply is untouched, and echoes never reach the prompt.
    reply = seg(AudioSource.MIC, "I trained a gradient boosted model for churn.", 23_000, 25_000)
    client.portal.call(runtime._on_final, reply)
    assert runtime.segments[reply.segment_id].echo_of is None
    question = next(iter(runtime.questions.values()))
    built = client.portal.call(runtime._build_context, question, AnswerStyle.QUICK)
    mic_turns = [t for speaker, t in built.recent_turns if speaker == "candidate"]
    assert mic_turns == [reply.text]


# --------------------------------------------------------------- reasoning effort


def test_reasoning_effort_sent_only_for_listed_model() -> None:
    llm = OpenAILLM(
        SecretStr("sk-test-not-real"),
        "fast-model",
        "strong-model",
        reasoning_effort={"fast-model": "none"},
    )
    fast = llm.request_body(ctx(AnswerStyle.QUICK, QuestionKind.BEHAVIORAL))
    assert fast["model"] == "fast-model" and fast["reasoning"] == {"effort": "none"}
    strong = llm.request_body(ctx(AnswerStyle.SYSTEM_DESIGN, QuestionKind.SYSTEM_DESIGN))
    assert strong["model"] == "strong-model" and "reasoning" not in strong


def test_reasoning_effort_setting_parses_json_and_blank() -> None:
    s = make_settings(openai_reasoning_effort='{"openai/gpt-6-luna":"none"}')
    assert s.openai_reasoning_effort == {"openai/gpt-6-luna": "none"}
    assert make_settings(openai_reasoning_effort="").openai_reasoning_effort == {}


def test_design_and_code_answers_get_room() -> None:
    assert ctx(AnswerStyle.SYSTEM_DESIGN, QuestionKind.SYSTEM_DESIGN).max_output_tokens >= 2400
    assert ctx(AnswerStyle.CODE, QuestionKind.CODING).max_output_tokens >= 2400
    assert ctx(AnswerStyle.QUICK, QuestionKind.TECHNICAL).max_output_tokens == 800


# ------------------------------------------------------ behavioural, no evidence


def _chunk(doc: UUID, ordinal: int, section: str, text: str) -> ChunkRecord:
    return ChunkRecord(uuid4(), doc, uuid4(), ordinal, section, f"p{ordinal}", text)


def test_background_evidence_prefers_resume_experience() -> None:
    resume, repo = uuid4(), uuid4()
    chunks = [
        _chunk(resume, 0, "Education", "B.Tech CSE"),
        _chunk(resume, 1, "Experience", "Backend intern: WhatsApp ordering, FTP storage"),
        _chunk(resume, 2, "Projects", "Redis-compatible server in C++20"),
        _chunk(repo, 0, "README", "redis-from-scratch"),
    ]
    labels = {resume: "Resume", repo: "repo/README.md"}
    picked = background_evidence(chunks, labels)
    assert [e.chunk.section for e in picked] == ["Experience", "Projects"]
    assert [e.evidence_id for e in picked] == ["E1", "E2"]


def test_background_prompt_forbids_inventing_and_scaffolds() -> None:
    resume = uuid4()
    ev = background_evidence(
        [_chunk(resume, 0, "Projects", "Redis-compatible server in C++20")], {resume: "Resume"}
    )
    c = ctx(AnswerStyle.STAR, QuestionKind.BEHAVIORAL, evidence=ev, evidence_is_background=True)
    user = build_messages(c)[1]["content"]
    assert "none of it describes the specific event" in user
    assert "[bracketed blanks]" in user and "never 'Not provided'" in user
    notes = missing_evidence_notes(
        QuestionKind.BEHAVIORAL, AnswerStyle.STAR, ev, [], background=True
    )
    assert notes and "fill the [blanks]" in notes[0]
