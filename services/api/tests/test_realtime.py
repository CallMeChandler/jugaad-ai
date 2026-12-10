from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.contracts.audio_frame import AudioFrame, encode_frame
from app.contracts.common import AudioSource
from app.deps import Deps
from app.providers.fake_llm import FakeLLM
from tests.conftest import ALICE, DEMO, Realtime, consent, create_session, open_realtime


def _answer_events(rt: Realtime, answer_id: str) -> list[dict[str, Any]]:
    return [
        m
        for m in rt.received
        if m["type"].startswith("answer.") and m["payload"].get("answer_id") == answer_id
    ]


def test_ticket_is_one_use_and_session_bound(client: TestClient) -> None:
    s = create_session(client)
    ticket = client.post(f"/v1/sessions/{s['id']}/connect", headers=DEMO).json()["ticket"]
    other = create_session(client)
    # Wrong session id → refused (and the ticket is consumed).
    with client.websocket_connect(f"/v1/realtime/{other['id']}") as ws:
        rt = Realtime(ws, other["id"])
        rt.send("session.auth", {"ticket": ticket})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401
    with client.websocket_connect(f"/v1/realtime/{s['id']}") as ws:
        rt = Realtime(ws, s["id"])
        rt.send("session.auth", {"ticket": ticket})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401


def test_first_message_must_be_auth(client: TestClient) -> None:
    s = create_session(client)
    with client.websocket_connect(f"/v1/realtime/{s['id']}") as ws:
        rt = Realtime(ws, s["id"])
        rt.send("ping")
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4400


def test_origin_allowlist(client: TestClient) -> None:
    s = create_session(client)
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(
            f"/v1/realtime/{s['id']}", headers={"Origin": "https://evil.example"}
        ) as ws,
    ):
        ws.receive_json()
    assert exc.value.code == 4403


def test_typed_question_streams_structured_answer(client: TestClient) -> None:
    client.get("/v1/me", headers=DEMO)
    docs = [d["id"] for d in client.get("/v1/documents", headers=DEMO).json()["items"]]
    s = create_session(client, document_ids=docs)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        state = rt.until_type("session.state")
        assert state["payload"]["status"] == "ready"
        assert state["payload"]["provider_mode"] == "mock"
        assert state["payload"]["capture_active"] is False
        rt.send("question.ask", {"text": "How would you design a cache for merchant config?"})
        q = rt.until_type("question.detected")["payload"]
        assert q["origin"] == "manual" and q["kind"] == "system_design"
        started = rt.until_type("answer.started")["payload"]
        assert started["model_label"] == "mock-fixture-llm"
        done = rt.until_type("answer.completed")["payload"]
        deltas = [m["payload"] for m in rt.received if m["type"] == "answer.delta"]
        assert [d["delta_seq"] for d in deltas] == list(range(len(deltas)))
        assert "".join(d["text"] for d in deltas) == done["markdown"]
        kinds = {sec["kind"] for sec in done["sections"]}
        assert {"summary", "clarify", "design", "tradeoffs"} <= kinds
        assert done["first_token_ms"] is not None
        seqs = [m["seq"] for m in rt.received]
        assert seqs == sorted(seqs)


def test_behavioral_answer_is_grounded_in_evidence(client: TestClient) -> None:
    client.get("/v1/me", headers=DEMO)
    docs = [d["id"] for d in client.get("/v1/documents", headers=DEMO).json()["items"]]
    s = create_session(client, document_ids=docs)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send(
            "question.ask", {"text": "Tell me about a time you disagreed with a product manager."}
        )
        done = rt.until_type("answer.completed")["payload"]
        assert done["evidence"], "behavioral answer must cite evidence"
        assert all(e["label"].startswith("Resume") for e in done["evidence"])
        assert "rate limits" in done["markdown"]
        assert done["missing_evidence"] == []


def test_behavioral_without_documents_flags_missing_evidence(client: TestClient) -> None:
    s = create_session(client, headers=ALICE)
    cm, rt = open_realtime(client, s["id"], headers=ALICE)
    with cm:
        rt.send("question.ask", {"text": "Tell me about a time you led a migration."})
        done = rt.until_type("answer.completed")["payload"]
        assert done["evidence"] == []
        assert done["missing_evidence"]
        assert "No matching experience" in done["markdown"]


def test_cancel_and_supersede_never_splice(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(mock_stream_delay_ms=15)
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "Design a URL shortener."})
        q = rt.until_type("question.detected")["payload"]
        first = rt.until_type("answer.started")["payload"]
        rt.until_type("answer.delta")
        # Re-ask same question → new revision supersedes the running answer.
        rt.send(
            "question.ask", {"text": "Design a URL shortener.", "question_id": q["question_id"]}
        )
        rt.until(
            lambda m: (
                m["type"] == "answer.cancelled" and m["payload"]["answer_id"] == first["answer_id"]
            )
        )
        second = rt.until(
            lambda m: m["type"] == "answer.started" and m["payload"]["revision"] == 2
        )["payload"]
        rt.until_type("answer.delta")
        rt.send("question.cancel", {"question_id": q["question_id"], "revision": 2})
        cancelled = rt.until(
            lambda m: (
                m["type"] == "answer.cancelled" and m["payload"]["answer_id"] == second["answer_id"]
            )
        )["payload"]
        assert cancelled["reason"] == "user"
        # After cancellation no further deltas for the cancelled answers.
        rt.send("ping")
        rt.until_type("pong")
        for answer in (first, second):
            events = _answer_events(rt, answer["answer_id"])
            assert events[-1]["type"] == "answer.cancelled"
            revisions = {e["payload"]["revision"] for e in events}
            assert len(revisions) == 1
        first_events = _answer_events(rt, first["answer_id"])
        assert all(e["payload"]["revision"] == 1 for e in first_events)


def test_simulated_dialogue_detects_questions_and_auto_suggests(client: TestClient) -> None:
    s = create_session(client, auto_suggest=True)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("session.start", {"sources": ["simulated"]})
        state = rt.until(
            lambda m: m["type"] == "session.state" and m["payload"]["status"] == "running"
        )
        # Simulated input is not capture.
        assert state["payload"]["capture_active"] is False
        rt.until(lambda m: m["type"] == "answer.completed", limit=20000)
        questions = [m for m in rt.received if m["type"] == "question.detected"]
        assert questions
        assert all(q["payload"]["origin"] == "detected" for q in questions)
        finals = [m for m in rt.received if m["type"] == "transcript.final"]
        assert finals and all(f["payload"]["source"] == "simulated" for f in finals)
        assert any(f["payload"]["speaker_label"] == "interviewer" for f in finals)
        rt.send("session.stop")
        rt.until(lambda m: m["type"] == "session.state" and m["payload"]["status"] == "ended")


def test_pause_cancels_answers_and_resume(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(mock_stream_delay_ms=20)
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("session.start", {"sources": []})
        rt.until(lambda m: m["type"] == "session.state" and m["payload"]["status"] == "running")
        rt.send("question.ask", {"text": "Implement an LRU cache with get and put in O(1) time."})
        rt.until_type("answer.delta")
        rt.send("session.pause")
        c = rt.until_type("answer.cancelled")["payload"]
        assert c["reason"] == "session_paused"
        # State and cancellation may arrive in either order.
        if not any(
            m["type"] == "session.state" and m["payload"]["status"] == "paused" for m in rt.received
        ):
            rt.until(lambda m: m["type"] == "session.state" and m["payload"]["status"] == "paused")
        rt.send("session.pause")
        err = rt.until_type("error")["payload"]
        assert err["code"] == "invalid_state"
        rt.send("session.resume")
        rt.until(lambda m: m["type"] == "session.state" and m["payload"]["status"] == "running")


def test_reconnect_replays_from_last_ack(client: TestClient) -> None:
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "Explain optimistic vs pessimistic locking."})
        done = rt.until_type("answer.completed")
        mid_seq = done["seq"] - 5
    cm2, rt2 = open_realtime(client, s["id"], last_server_seq=mid_seq)
    with cm2:
        replayed = rt2.until(lambda m: m["event_id"] == done["event_id"])
        assert replayed["seq"] == done["seq"]
        assert rt2.received[0]["seq"] == mid_seq + 1


def test_replay_gap_sends_snapshot(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(replay_window=16)
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "Design a URL shortener."})
        rt.until_type("answer.completed")
    cm2, rt2 = open_realtime(client, s["id"], last_server_seq=1)
    with cm2:
        gap = rt2.until_type("replay.gap")["payload"]
        assert gap["first_missing_seq"] == 2
        snap = rt2.until_type("session.snapshot")["payload"]
        assert len(snap["answers"]) == 1 and len(snap["questions"]) == 1


def test_restricted_socket_refused(client: TestClient) -> None:
    s = create_session(client, mode="restricted")
    assert client.post(f"/v1/sessions/{s['id']}/connect", headers=DEMO).status_code == 409


def _pcm(n: int = 1600, amp: int = 1000) -> bytes:
    return b"".join(
        int(amp if i % 20 < 10 else -amp).to_bytes(2, "little", signed=True) for i in range(n)
    )


def test_mic_requires_consent_and_meters_audio(client: TestClient) -> None:
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("session.start", {"sources": ["mic"]})
        err = rt.until_type("error")["payload"]
        assert err["code"] == "consent_required"
    assert consent(client, s["id"]).status_code == 200
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("session.start", {"sources": ["mic"]})
        st = rt.until(
            lambda m: m["type"] == "session.state" and m["payload"]["status"] == "running"
        )
        assert st["payload"]["capture_active"] is True
        # System audio was not consented → frames rejected.
        rt.ws.send_bytes(encode_frame(AudioFrame(AudioSource.SYSTEM, 0, 0, _pcm())))
        assert rt.until_type("error")["payload"]["code"] == "source_not_active"
        # 50 × 100 ms frames with one sequence gap and one duplicate.
        ts = 0
        for seq in [*range(0, 20), 19, *range(25, 55)]:
            rt.ws.send_bytes(encode_frame(AudioFrame(AudioSource.MIC, seq, ts, _pcm())))
            ts += 100_000
        gap = rt.until_type("audio.gap")["payload"]
        assert gap["reason"] == "sequence_gap" and gap["source"] == "mic"
        final = rt.until(lambda m: m["type"] == "transcript.final")["payload"]
        assert final["text"].startswith("[mock STT — no transcription]")
        assert final["speaker_label"] == "candidate"
        rt.send("session.stop")
        rt.until(lambda m: m["type"] == "session.state" and m["payload"]["status"] == "ended")
    usage = client.get("/v1/usage", headers=DEMO).json()["quota"]
    # 50 unique frames × 100 ms = 5 s (duplicate frame not metered).
    assert usage["practice_seconds_used"] == 5


def test_audio_uplink_role_is_frames_only(client: TestClient) -> None:
    """A native uplink socket streams frames but gets no events and cannot control."""
    s = create_session(client)
    assert consent(client, s["id"]).status_code == 200
    cm, ui = open_realtime(client, s["id"])
    with cm:
        ui.send("session.start", {"sources": ["mic"]})
        ui.until(lambda m: m["type"] == "session.state" and m["payload"]["status"] == "running")
        cm2, up = open_realtime(client, s["id"], role="audio")
        with cm2:
            # Control commands are refused on the audio role.
            up.send("session.stop")
            err = up.recv()
            assert err["type"] == "error"
            assert err["payload"]["code"] == "forbidden_for_role"
            up.send("ping")
            assert up.recv()["type"] == "pong"
            ts = 0
            for seq in range(0, 50):
                up.ws.send_bytes(encode_frame(AudioFrame(AudioSource.MIC, seq, ts, _pcm())))
                ts += 100_000
            final = ui.until(lambda m: m["type"] == "transcript.final")["payload"]
            assert final["source"] == "mic"
        # Closing the uplink does not flip the session to reconnecting.
        ui.send("ping")
        ui.until_type("pong")
        assert not any(
            m["type"] == "session.state" and m["payload"]["status"] == "reconnecting"
            for m in ui.received
        )
        # The uplink never received the event stream (no session.state).
        assert all(m["type"] in {"error", "pong"} for m in up.received)


def test_malformed_audio_frame(client: TestClient) -> None:
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.ws.send_bytes(b"not a frame")
        assert rt.until_type("error")["payload"]["code"] == "bad_audio_frame"


def test_provider_failure_is_reported_retryable(client: TestClient) -> None:
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    assert isinstance(deps.llm, FakeLLM)
    deps.llm.fail_next = 1
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "Design a URL shortener."})
        failed = rt.until_type("answer.failed")["payload"]
        assert failed["retryable"] is True
        # Retry (new revision) succeeds.
        rt.send(
            "question.ask",
            {"text": "Design a URL shortener.", "question_id": failed["question_id"]},
        )
        done = rt.until_type("answer.completed")["payload"]
        assert done["revision"] == 2


def test_transcript_edit_revisions(client: TestClient) -> None:
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("session.start", {"sources": ["simulated"]})
        seg = rt.until_type("transcript.final")["payload"]
        rt.send(
            "transcript.edit",
            {"segment_id": seg["segment_id"], "expected_revision": 1, "text": "Corrected text"},
        )
        edited = rt.until(
            lambda m: (
                m["type"] == "transcript.final"
                and m["payload"]["segment_id"] == seg["segment_id"]
                and m["payload"]["revision"] == 2
            )
        )["payload"]
        assert edited["edited"] is True and edited["text"] == "Corrected text"
        rt.send(
            "transcript.edit",
            {"segment_id": seg["segment_id"], "expected_revision": 1, "text": "Stale"},
        )
        assert rt.until_type("error")["payload"]["code"] == "revision_conflict"


def test_invalid_event_rejected_without_echo(client: TestClient) -> None:
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "x" * 3000})
        err = rt.until_type("error")["payload"]
        assert err["code"] == "invalid_event"
        assert "xxx" not in err["message"]


def test_export_unsaved_session_from_memory_then_gone(client: TestClient) -> None:
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "Design a URL shortener."})
        rt.until_type("answer.completed")
    md = client.get(f"/v1/sessions/{s['id']}/export?format=md", headers=DEMO)
    assert md.status_code == 200 and "Design a URL shortener." in md.text
    client.post(f"/v1/sessions/{s['id']}/end", headers=DEMO)
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    client.portal.call(deps.manager.discard, UUID(s["id"]))  # type: ignore[union-attr]
    r = client.get(f"/v1/sessions/{s['id']}/export", headers=DEMO)
    assert r.status_code == 409 and r.json()["code"] == "content_not_retained"


def test_saved_session_content_is_retained(client: TestClient) -> None:
    s = create_session(client, save_content=True)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "Design a URL shortener."})
        rt.until_type("answer.completed")
    client.post(f"/v1/sessions/{s['id']}/end", headers=DEMO)
    body = client.get(f"/v1/sessions/{s['id']}/export", headers=DEMO).json()
    assert len(body["questions"]) == 1 and len(body["answers"]) == 1


def test_oneshot_seq_never_exceeds_delivered(client_factory: Callable[..., TestClient]) -> None:
    """Regression: pong/error replies must not carry a seq the client has not received."""
    client = client_factory(mock_stream_delay_ms=1)
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "Design a URL shortener."})
        for _ in range(20):
            rt.send("ping")
        rt.until_type("answer.completed")
        max_buffered = 0
        for m in rt.received:
            if m["type"] in ("pong", "error"):
                assert m["seq"] <= max_buffered
            else:
                max_buffered = max(max_buffered, m["seq"])


def test_provider_gap_becomes_audio_gap_event(client: TestClient) -> None:
    """An STT outage (SttGap) is surfaced to the client, never papered over."""
    import asyncio as _asyncio
    from collections.abc import AsyncIterator as _AsyncIterator

    from app.contracts.common import ProviderMode
    from app.providers.base import SttEvent, SttGap, SttResult

    class GapStream:
        def __init__(self) -> None:
            self.q: _asyncio.Queue[SttEvent | None] = _asyncio.Queue()
            self.n = 0

        async def send(self, frame: AudioFrame) -> None:
            self.n += 1
            if self.n == 2:
                await self.q.put(SttGap(100, 400, "provider_reconnect"))
                await self.q.put(SttResult(True, "after the outage", 400, 900))

        async def results(self) -> _AsyncIterator[SttEvent]:
            while (item := await self.q.get()) is not None:
                yield item

        async def close(self) -> None:
            await self.q.put(None)

    class GapStt:
        name = "gap-test"
        mode = ProviderMode.MOCK

        async def open(self, source: AudioSource, language: str) -> GapStream:
            return GapStream()

    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    deps.stt = GapStt()
    s = create_session(client)
    assert consent(client, s["id"]).status_code == 200
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("session.start", {"sources": ["mic"]})
        rt.until(lambda m: m["type"] == "session.state" and m["payload"]["status"] == "running")
        for seq in range(2):
            rt.ws.send_bytes(encode_frame(AudioFrame(AudioSource.MIC, seq, seq * 100_000, _pcm())))
        gap = rt.until_type("audio.gap")["payload"]
        assert gap["reason"] == "provider_reconnect"
        assert gap["end_ms"] - gap["start_ms"] == 300
        final = rt.until_type("transcript.final")["payload"]
        assert final["text"] == "after the outage"


def test_authorized_live_system_audio_frames_are_transcribed_as_other_participants(
    client: TestClient,
) -> None:
    s = create_session(client, mode="authorized_live")
    r = consent(
        client,
        s["id"],
        sources=["system"],
        organizer_permits_ai=True,
        participants_consent=True,
    )
    assert r.status_code == 200, r.text
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("session.start", {"sources": ["system"]})
        st = rt.until(
            lambda m: m["type"] == "session.state" and m["payload"]["status"] == "running"
        )
        assert st["payload"]["active_sources"] == ["system"]
        assert st["payload"]["capture_active"] is True
        # Mic was not consented in this session → its frames are rejected.
        rt.ws.send_bytes(encode_frame(AudioFrame(AudioSource.MIC, 0, 0, _pcm())))
        assert rt.until_type("error")["payload"]["code"] == "source_not_active"
        for seq in range(45):  # 4.5 s: the mock STT finalizes every 4 s of audio
            rt.ws.send_bytes(
                encode_frame(AudioFrame(AudioSource.SYSTEM, seq, seq * 100_000, _pcm()))
            )
        final = rt.until(lambda m: m["type"] == "transcript.final")["payload"]
        assert final["source"] == "system"
        assert final["speaker_label"] == "unknown"
        rt.send("session.stop")


def test_janitor_reaps_abandoned_ready_session(client: TestClient) -> None:
    """Regression (2-hour soak): a practice session is READY, not RUNNING, while
    answering, so a socket dropped mid-answer left the runtime in memory forever."""
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    s = create_session(client)
    sid = UUID(s["id"])
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "Explain optimistic vs pessimistic locking."})
        rt.until_type("answer.delta")
    runtime = deps.manager.get(sid)
    assert runtime is not None and runtime.connected == 0
    assert runtime.status == "ready"

    client.portal.call(deps.manager.sweep)
    assert runtime.status == "ready", "still inside the reconnect grace period"

    runtime.last_seen -= deps.settings.reconnect_grace_s + 1
    client.portal.call(deps.manager.sweep)
    assert runtime.status == "ended"
    assert client.get(f"/v1/sessions/{s['id']}", headers=DEMO).json()["status"] == "ended"

    deps.manager._ended_at[sid] -= deps.settings.unsaved_session_ttl_s + 1
    client.portal.call(deps.manager.sweep)
    assert deps.manager.get(sid) is None, "runtime released after the unsaved TTL"
