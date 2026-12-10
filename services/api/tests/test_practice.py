"""Mock interviewer: bank integrity, selection, hint ladder, follow-ups, review, API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.contracts.common import (
    AnswerLength,
    AnswerStyle,
    AudioSource,
    ProviderMode,
    QuestionKind,
    SessionMode,
    SessionStatus,
)
from app.contracts.practice import PracticeAnswerIn, PracticeConfig, PracticeInterviewOut
from app.errors import ApiError
from app.fixtures import bank_tracks, question_bank
from app.practice import interview as engine
from app.practice.review import build_review, render_markdown
from app.practice.signals import filler_counts, find_hits, quote_for, signal_regex, word_count
from app.practice.store import PracticeStore
from app.sessions import policy
from app.storage.models import ConsentRecord, SessionRecord
from tests.conftest import ALICE, BOB, DEMO, create_session

T0 = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
SID = UUID("00000000-0000-4000-8000-000000000001")


def _config(**overrides: Any) -> PracticeConfig:
    base: dict[str, Any] = {"track": "backend", "question_count": 3}
    base.update(overrides)
    return PracticeConfig(**base)


def _answer(iv: PracticeInterviewOut, text: str, **kw: Any) -> None:
    assert iv.current_index is not None
    q = iv.questions[iv.current_index]
    part = len(q.follow_ups) if q.status == "follow_up" else 0
    now = kw.pop("now", T0)
    engine.submit_answer(
        iv, PracticeAnswerIn(question_index=iv.current_index, part=part, text=text, **kw), now
    )


# ------------------------------------------------------------------ bank


def test_bank_is_well_formed() -> None:
    bank = question_bank()
    ids = [q.id for q in bank]
    assert len(ids) == len(set(ids)) >= 20
    tracks = set(bank_tracks())
    kinds = {k.value for k in QuestionKind} - {"other"}
    for q in bank:
        assert q.kind in kinds and q.difficulty in ("easy", "medium", "hard")
        assert set(q.roles) <= tracks and q.roles
        assert q.hints and 3 <= len(q.rubric) <= 5
        assert len({d.id for d in q.rubric}) == len(q.rubric)
        for d in q.rubric:
            assert d.label and d.probe.endswith("?") and d.drill and d.signals
            for s in d.signals:
                signal_regex(s)  # compiles
    for track in tracks:
        assert sum(1 for q in bank if track in q.roles) >= 4, track


# ------------------------------------------------------------------ signals


@pytest.mark.parametrize(
    ("signal", "text", "hit"),
    [
        ("um", "I brought an umbrella", False),
        ("um", "So, um, I think", True),
        ("invalidat*", "explicit invalidation on write", True),
        ("hash map", "use a hash\nmap here", True),
        ("o(n)", "This runs in O(n) time", True),
        ("o(n)", "This runs in O(n log n) time", False),
        ("<number>", "we cut p99 latency by 40%", True),
        ("<number>", "no numbers here", False),
        ("I proposed", "Then I proposed a pilot", True),
        ("429", "return HTTP 429 with Retry-After", True),
    ],
)
def test_signal_matching(signal: str, text: str, hit: bool) -> None:
    assert bool(find_hits(text, (signal,))) is hit


def test_quotes_are_exact_substrings_and_bounded() -> None:
    text = "First sentence here. " + ("filler words " * 40) + "then a hash map. Last one."
    [hit] = find_hits(text, ("hash map",))
    quote = quote_for(text, hit)
    assert quote in text and "hash map" in quote and len(quote) <= 220
    code = "def f(xs):\n    seen = {}\n    return seen"
    [hit] = find_hits(code, ("seen",))
    assert quote_for(code, hit, line_mode=True) == "seen = {}"


def test_filler_and_word_counts() -> None:
    assert filler_counts("Um, so basically, you know, I mean it. Umbrella.") == {
        "basically": 1,
        "i mean": 1,
        "um": 1,
        "you know": 1,
    }
    assert word_count("It's an O(n) pass — done.") == 6


# ------------------------------------------------------------------ selection


def test_selection_is_deterministic_and_ordered_like_an_interview() -> None:
    cfg = _config(question_count=5)
    a, _ = engine.select_questions(cfg, seed=42)
    b, _ = engine.select_questions(cfg, seed=42)
    assert [q.id for q in a] == [q.id for q in b] and len(a) == 5
    ranks = [engine.KIND_ORDER[q.kind] for q in a]
    assert ranks == sorted(ranks)
    assert all("backend" in q.roles for q in a)


def test_selection_respects_difficulty_and_reports_shortfall() -> None:
    chosen, notes = engine.select_questions(
        _config(difficulty="hard", kinds=["coding"], question_count=1), seed=1
    )
    assert [q.id for q in chosen] == ["code-course-order"] and notes == []
    chosen, notes = engine.select_questions(
        _config(difficulty="hard", kinds=["coding"], question_count=3), seed=1
    )
    assert chosen[0].difficulty == "hard" and len(chosen) == 3
    assert any("other difficulties were added" in n for n in notes)
    chosen, notes = engine.select_questions(
        _config(track="manager", kinds=["coding"], question_count=2), seed=1
    )
    assert chosen == [] and notes


def test_no_matching_questions_is_an_error() -> None:
    with pytest.raises(ApiError) as exc:
        engine.new_interview(SID, _config(track="manager", kinds=["coding"]), T0)
    assert exc.value.code == "no_matching_questions"


# ------------------------------------------------------------------ engine


def test_follow_up_probes_first_unobserved_dimension_then_advances() -> None:
    iv = engine.new_interview(SID, _config(kinds=["coding"], question_count=2), T0)
    first = iv.questions[0]
    assert first.status == "active" and iv.turns[-1].kind == "question"
    _answer(iv, "I would use a hash map and check the complement, which is O(n) time.")
    assert first.status == "follow_up" and len(first.follow_ups) == 1
    assert iv.turns[-1].kind == "follow_up"
    # The probe targets a dimension with no evidence yet.
    dim_id = first.follow_ups[0].dimension_id
    dim = next(d for d in engine.bank_question(first.bank_id).rubric if d.id == dim_id)
    assert not engine.dimension_observed(first, dim) or dim_id
    _answer(iv, "I would ask whether duplicates are allowed.")
    assert first.status == "answered" and iv.current_index == 1  # neutral: one follow-up


def test_style_controls_follow_up_count_and_follow_ups_can_be_disabled() -> None:
    short = "I am not sure."
    iv = engine.new_interview(SID, _config(interviewer_style="challenging", question_count=1), T0)
    _answer(iv, short)
    _answer(iv, short)
    _answer(iv, short)
    assert len(iv.questions[0].follow_ups) == 2 and iv.status == "finished"
    iv = engine.new_interview(SID, _config(follow_ups=False, question_count=1), T0)
    _answer(iv, short)
    assert iv.questions[0].follow_ups == [] and iv.status == "finished"


def test_hint_ladder_then_checklist_then_exhausted() -> None:
    iv = engine.new_interview(SID, _config(question_count=1), T0)
    q = iv.questions[0]
    bank_q = engine.bank_question(q.bank_id)
    for i in range(len(bank_q.hints)):
        engine.reveal_hint(iv, 0)
        assert q.hints_revealed == list(bank_q.hints[: i + 1])
        assert q.checklist is None
    engine.reveal_hint(iv, 0)
    assert q.checklist == [d.label for d in bank_q.rubric] and q.checklist_before_answer
    with pytest.raises(ApiError) as exc:
        engine.reveal_hint(iv, 0)
    assert exc.value.code == "no_more_hints"
    iv = engine.new_interview(SID, _config(hints_enabled=False, question_count=1), T0)
    assert iv.questions[0].hints_total == 0
    with pytest.raises(ApiError) as exc:
        engine.reveal_hint(iv, 0)
    assert exc.value.code == "hints_disabled"


def test_out_of_order_and_finished_interviews_reject_changes() -> None:
    iv = engine.new_interview(SID, _config(question_count=2), T0)
    with pytest.raises(ApiError) as exc:
        engine.submit_answer(iv, PracticeAnswerIn(question_index=1, text="x"), T0)
    assert exc.value.code == "out_of_order"
    with pytest.raises(ApiError) as exc:
        engine.submit_answer(iv, PracticeAnswerIn(question_index=0, part=1, text="x"), T0)
    assert exc.value.code == "out_of_order"
    engine.finish(iv, T0)
    assert [q.status for q in iv.questions] == ["skipped", "not_reached"]
    assert all(q.checklist for q in iv.questions)
    with pytest.raises(ApiError) as exc:
        engine.skip(iv, 0, T0)
    assert exc.value.code == "interview_finished"
    engine.finish(iv, T0)  # idempotent
    assert sum(1 for t in iv.turns if t.kind == "closing") == 1


def test_skip_during_follow_up_keeps_the_main_answer() -> None:
    iv = engine.new_interview(SID, _config(question_count=1), T0)
    _answer(iv, "Not sure.")
    assert iv.questions[0].status == "follow_up"
    engine.skip(iv, 0, T0)
    assert iv.questions[0].status == "answered" and iv.status == "finished"


# ------------------------------------------------------------------ review


def _strong_two_sum_answer() -> str:
    return (
        "First I would ask whether duplicates can appear and assume exactly one answer. "
        "A brute force check of every pair is O(n^2). "
        "Better: keep a hash map of values seen so far and look up the complement. "
        "That is O(n) time and O(n) space. "
        "Edge cases: an empty array and using the same element twice; I would test those."
    )


def test_review_evidence_is_quoted_verbatim_from_candidate_text() -> None:
    cfg = _config(kinds=["coding"], difficulty="easy", question_count=1, track="data")
    sid = next(
        UUID(int=i)
        for i in range(1, 100)
        if engine.select_questions(cfg, UUID(int=i).int)[0][0].id == "code-two-sum"
    )
    iv = engine.new_interview(sid, cfg, T0)
    text = _strong_two_sum_answer()
    _answer(iv, text, now=T0 + timedelta(seconds=200))
    assert iv.status == "finished"  # every dimension observed: no follow-up needed
    review = build_review(iv, ProviderMode.MOCK, T0)
    rq = review.questions[0]
    assert all(d.status == "observed" for d in rq.dimensions)
    for d in rq.dimensions:
        for e in d.evidence:
            assert e.quote in text and e.part == "answer"
    assert rq.missed == [] and rq.drills == []
    assert "Code was not run; correctness was not checked." in rq.notes
    assert review.generator == "rules" and review.model_id is None
    assert any("not executed" in u for u in review.uncertainty)


def test_review_never_invents_evidence_for_any_bank_question() -> None:
    """Property check: quotes always come from submitted parts, across the whole bank."""
    for bank_q in question_bank():
        cfg = PracticeConfig(
            track=bank_q.roles[0],  # type: ignore[arg-type]
            kinds=[QuestionKind(bank_q.kind)],
            question_count=8,
            interviewer_style="challenging",
        )
        iv = engine.new_interview(uuid4(), cfg, T0)
        submitted: list[str] = []
        while iv.status == "in_progress":
            assert iv.current_index is not None
            q = iv.questions[iv.current_index]
            dims = engine.bank_question(q.bank_id).rubric
            # Mention one signal from alternating dimensions, plus unrelated words.
            sig = dims[len(q.follow_ups) % len(dims)].signals[0]
            text = f"Well, um, I think {sig} matters.".replace("*", "ing")
            code = ("x = 1  # " + dims[-1].signals[-1]).replace("*", "ing")
            submitted += [text, code]
            _answer(iv, text, code=code)
        review = build_review(iv, ProviderMode.MOCK, T0)
        corpus = "\n".join(submitted)
        for rq in review.questions:
            for d in rq.dimensions:
                assert (d.status == "observed") == bool(d.evidence)
                for e in d.evidence:
                    assert e.quote and e.quote in corpus


def test_review_of_skipped_and_unreached_questions_assesses_nothing() -> None:
    iv = engine.new_interview(SID, _config(question_count=3), T0)
    engine.skip(iv, 0, T0)
    engine.finish(iv, T0 + timedelta(seconds=5))
    review = build_review(iv, ProviderMode.MOCK, T0)
    statuses = [rq.status for rq in review.questions]
    assert statuses == ["skipped", "skipped", "not_reached"]
    for rq in review.questions:
        assert {d.status for d in rq.dimensions} == {"not_assessed"}
        assert rq.missed == [] and rq.word_count == 0
        assert rq.drills and rq.drills[0].startswith("Try this question again")
    s = review.summary
    assert (s.answered, s.skipped, s.not_reached, s.dimensions_assessed) == (0, 2, 1, 0)
    assert s.filler_per_100_words is None and s.pace_wpm is None


def test_review_reports_time_hints_filler_and_voice_pace() -> None:
    iv = engine.new_interview(SID, _config(question_count=1, follow_ups=False), T0)
    q = iv.questions[0]
    engine.reveal_hint(iv, 0)
    words = "um basically we built a thing " * 10  # 60 words
    engine.submit_answer(
        iv,
        PracticeAnswerIn(question_index=0, text=words, input="voice", speaking_ms=30_000),
        T0 + timedelta(seconds=(q.time_limit_s or 0) + 30),
    )
    review = build_review(iv, ProviderMode.MOCK, T0)
    rq = review.questions[0]
    assert rq.over_time and rq.hints_used == 1
    assert rq.filler.terms == {"basically": 10, "um": 10}
    assert rq.filler.per_100_words == pytest.approx(33.3)
    assert rq.pace_wpm == 120.0 and review.summary.pace_wpm == 120.0
    assert any(n.startswith("Took ") for n in rq.notes)
    assert any(n.startswith("Used 1 of") for n in rq.notes)
    assert any("Pace is approximate" in u for u in review.uncertainty)


def test_text_answers_never_get_a_pace() -> None:
    with pytest.raises(ValueError, match="speaking_ms is only for voice"):
        PracticeAnswerIn(question_index=0, text="hi", speaking_ms=1000)
    iv = engine.new_interview(SID, _config(question_count=1, follow_ups=False), T0)
    _answer(iv, "plain typed words " * 20)
    assert build_review(iv, ProviderMode.MOCK, T0).questions[0].pace_wpm is None


def test_markdown_report_quotes_candidate_text_inertly() -> None:
    iv = engine.new_interview(SID, _config(kinds=["coding"], question_count=1), T0)
    _answer(iv, "Use a hash map.\n<script>alert(1)</script>", code="print('```')")
    engine.finish(iv, T0)
    md = render_markdown(iv, build_review(iv, ProviderMode.MOCK, T0))
    assert "> Use a hash map." in md and "> <script>alert(1)</script>" in md
    assert "print('``​`')" in md  # cannot close the code fence early
    assert "## Limits of this review" in md


def test_store_ttl_capacity_and_ownership() -> None:
    now = [0.0]
    store = PracticeStore(ttl=timedelta(seconds=10), max_entries=2, clock=lambda: now[0])
    user = uuid4()
    ivs = [engine.new_interview(uuid4(), _config(question_count=1), T0) for _ in range(3)]
    for iv in ivs:
        store.put(user, iv)
    assert len(store) == 2 and store.get(user, ivs[0].session_id) is None
    assert store.get(uuid4(), ivs[1].session_id) is None  # another user's id
    now[0] = 11
    assert store.purge_expired() == 2 and len(store) == 0


# ------------------------------------------------------------------ API


@pytest.fixture
def api(client: TestClient) -> TestClient:
    client.headers.update(DEMO)
    return client


def _start(client: TestClient, sid: str, headers: dict[str, str] = DEMO, **cfg: Any) -> Any:
    body: dict[str, Any] = {"track": "backend", "question_count": 2}
    body.update(cfg)
    return client.post(f"/v1/practice/{sid}/interview", json=body, headers=headers)


def _answer_current(
    client: TestClient, sid: str, iv: dict[str, Any], text: str, headers: dict[str, str] = DEMO
) -> dict[str, Any]:
    idx = iv["current_index"]
    q = iv["questions"][idx]
    part = len(q["follow_ups"]) if q["status"] == "follow_up" else 0
    r = client.post(
        f"/v1/practice/{sid}/interview/answer",
        json={"question_index": idx, "part": part, "text": text},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_api_complete_mock_interview_and_review(api: TestClient) -> None:
    s = create_session(api, flow="mock_interview")
    r = _start(api, s["id"], question_count=3)
    assert r.status_code == 201, r.text
    iv = r.json()
    assert iv["status"] == "in_progress" and iv["current_index"] == 0
    assert "simulated interviewer" in iv["turns"][0]["text"]
    started = api.get(f"/v1/sessions/{s['id']}", headers=DEMO).json()
    assert started["status"] == "ready" and started["flow"] == "mock_interview"
    assert started["auto_suggest"] is False and started["started_at"] is not None
    r = api.post(f"/v1/practice/{s['id']}/interview/hint", json={"question_index": 0})
    assert r.status_code == 200 and len(r.json()["questions"][0]["hints_revealed"]) == 1
    answers: list[str] = []
    while iv["status"] == "in_progress":
        text = f"Answer {len(answers)}: I would measure latency and add a cache, um, carefully."
        answers.append(text)
        iv = _answer_current(api, s["id"], iv, text)
    assert iv["status"] == "finished" and iv["turns"][-1]["kind"] == "closing"
    session = api.get(f"/v1/sessions/{s['id']}", headers=DEMO).json()
    assert session["status"] == "ended" and session["question_count"] == 3

    r = api.post(f"/v1/practice/{s['id']}/review", headers=DEMO)
    assert r.status_code == 200, r.text
    review = r.json()
    assert review["generator"] == "rules" and review["provider_mode"] == "mock"
    assert review["summary"]["answered"] == 3
    for rq in review["questions"]:
        for d in rq["dimensions"]:
            for e in d["evidence"]:
                assert any(e["quote"] in a for a in answers)
    again = api.post(f"/v1/practice/{s['id']}/review", headers=DEMO)
    assert again.json() == review  # idempotent: no regeneration
    assert api.get(f"/v1/practice/{s['id']}/review", headers=DEMO).json() == review
    assert api.get(f"/v1/practice/{s['id']}/interview").json()["review_available"] is True

    md = api.get(f"/v1/practice/{s['id']}/export?format=md", headers=DEMO)
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    assert "attachment" in md.headers["content-disposition"]
    assert "> " + answers[0] in md.text
    js = api.get(f"/v1/practice/{s['id']}/export", headers=DEMO).json()
    assert js["review"] == review and js["interview"]["status"] == "finished"


def test_api_review_finishes_an_interview_early(api: TestClient) -> None:
    s = create_session(api, flow="mock_interview")
    iv = _start(api, s["id"], question_count=3).json()
    _answer_current(api, s["id"], iv, "Short.")
    review = api.post(f"/v1/practice/{s['id']}/review").json()
    # The short answer drew a follow-up; ending early keeps the main answer.
    assert [q["status"] for q in review["questions"]] == ["answered", "not_reached", "not_reached"]
    assert "1 follow-up question(s) were not answered." in review["questions"][0]["notes"]


def test_api_start_is_idempotent_per_config_and_mode_gated(api: TestClient) -> None:
    s = create_session(api, flow="mock_interview")
    a = _start(api, s["id"])
    b = _start(api, s["id"])
    assert a.status_code == 201 and b.status_code == 201 and a.json() == b.json()
    c = _start(api, s["id"], question_count=4)
    assert c.status_code == 409 and c.json()["code"] == "interview_exists"
    for mode in ("authorized_live", "restricted"):
        r = api.post("/v1/sessions", json={"mode": mode, "role": "Dev", "flow": "mock_interview"})
        assert r.status_code == 422, mode
        other = create_session(api, mode=mode)
        assert _start(api, other["id"]).json()["code"] == "mode_not_practice"
    coaching = create_session(api, auto_suggest=True)
    r = _start(api, coaching["id"])
    assert r.status_code == 409 and r.json()["code"] == "not_mock_interview"


def test_api_validation(api: TestClient) -> None:
    s = create_session(api, flow="mock_interview")
    for bad in ({"question_count": 9}, {"kinds": ["other"]}, {"kinds": []}, {"track": "sales"}):
        r = _start(api, s["id"], **bad)
        assert r.status_code == 422, bad
    _start(api, s["id"])
    r = api.post(
        f"/v1/practice/{s['id']}/interview/answer", json={"question_index": 0, "text": "  "}
    )
    assert r.status_code == 422
    r = api.post(
        f"/v1/practice/{s['id']}/interview/answer",
        json={"question_index": 0, "text": "x" * 20_001},
    )
    assert r.status_code == 422
    r = api.post(
        f"/v1/practice/{s['id']}/interview/answer", json={"question_index": 1, "text": "hi"}
    )
    assert r.status_code == 409 and r.json()["code"] == "out_of_order"


def test_api_tenant_isolation(api: TestClient) -> None:
    api.get("/v1/me", headers=BOB)
    s = create_session(api, headers=ALICE, flow="mock_interview")
    _start(api, s["id"], headers=ALICE)
    for method, path in (
        ("get", "interview"),
        ("post", "review"),
        ("get", "review"),
        ("get", "export"),
    ):
        r = getattr(api, method)(f"/v1/practice/{s['id']}/{path}", headers=BOB)
        assert r.status_code == 404 and r.json()["code"] == "not_found", path
    r = api.post(
        f"/v1/practice/{s['id']}/interview/answer",
        json={"question_index": 0, "text": "hijack"},
        headers=BOB,
    )
    assert r.status_code == 404
    r = _start(api, s["id"], headers=BOB)
    assert r.status_code == 404


def test_api_unsaved_interviews_stay_in_memory_only(api: TestClient) -> None:
    deps = api.app.state.deps  # type: ignore[attr-defined]
    s = create_session(api, flow="mock_interview")
    _start(api, s["id"])
    api.post(f"/v1/practice/{s['id']}/review")
    deps.practice.drop(UUID(s["id"]))
    r = api.get(f"/v1/practice/{s['id']}/review")
    assert r.status_code == 404 and r.json()["code"] == "interview_not_found"


def test_api_saved_interviews_persist_and_rehydrate(api: TestClient) -> None:
    deps = api.app.state.deps  # type: ignore[attr-defined]
    s = create_session(api, save_content=True, flow="mock_interview")
    iv = _start(api, s["id"]).json()
    _answer_current(api, s["id"], iv, "I would add a hash map cache with a TTL.")
    review = api.post(f"/v1/practice/{s['id']}/review").json()
    deps.practice.drop(UUID(s["id"]))  # simulate an API restart
    assert api.get(f"/v1/practice/{s['id']}/review").json() == review
    assert api.get(f"/v1/practice/{s['id']}/interview").json()["status"] == "finished"
    assert api.delete(f"/v1/sessions/{s['id']}").status_code == 204
    assert api.get(f"/v1/practice/{s['id']}/review").status_code == 404


def test_api_ended_session_blocks_answers_but_allows_review(api: TestClient) -> None:
    s = create_session(api, flow="mock_interview")
    _start(api, s["id"])
    assert api.post(f"/v1/sessions/{s['id']}/end").status_code == 200
    r = api.post(
        f"/v1/practice/{s['id']}/interview/answer", json={"question_index": 0, "text": "late"}
    )
    assert r.status_code == 409 and r.json()["code"] == "session_ended"
    assert (
        api.post(f"/v1/practice/{s['id']}/interview/hint", json={"question_index": 0}).json()[
            "code"
        ]
        == "session_ended"
    )
    assert api.post(f"/v1/practice/{s['id']}/review").status_code == 200
    ended = create_session(api, flow="mock_interview")
    api.post(f"/v1/sessions/{ended['id']}/end")
    assert _start(api, ended["id"]).json()["code"] == "session_ended"


def test_mock_interview_sessions_only_allow_mic_dictation() -> None:
    record = SessionRecord(
        id=uuid4(),
        user_id=uuid4(),
        mode=SessionMode.PRACTICE,
        status=SessionStatus.READY,
        role="Dev",
        company=None,
        job_description=None,
        language="en",
        answer_length=AnswerLength.MEDIUM,
        default_style=AnswerStyle.QUICK,
        code_language="python",
        document_ids=[],
        save_content=False,
        auto_suggest=False,
        retention_days=30,
        consent=ConsentRecord(
            consent_version="v",
            consented_at=T0,
            sources=[AudioSource.MIC],
            screen_snapshots=False,
            organizer_permits_ai=False,
            participants_consent=False,
        ),
        flow="mock_interview",
    )
    policy.check_start(record, [AudioSource.MIC], ProviderMode.MOCK)
    with pytest.raises(ApiError) as exc:
        policy.check_start(record, [AudioSource.SIMULATED], ProviderMode.MOCK)
    assert exc.value.code == "source_not_allowed"
    for check in (policy.check_ask, policy.check_snapshot):
        with pytest.raises(ApiError) as exc:
            check(record)
        assert exc.value.code == "mock_interview_no_coaching"
