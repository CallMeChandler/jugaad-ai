"""Live smoke test against a running API (default http://127.0.0.1:8000), mock mode.

  uv run python scripts/e2e_smoke.py [base_url]

Exercises real HTTP + WebSocket transport: health, demo profile, session create,
ticket connect, typed question → streamed answer, simulated interviewer → detected
question → auto-suggested answer, stop, export. Exits non-zero on failure.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from typing import Any

import httpx
import websockets

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
AUTH = {"Authorization": "Bearer mock-local-dev"}
ORIGIN = "http://127.0.0.1:1420"


def envelope(session_id: str, seq: int, type_: str, payload: dict[str, Any]) -> str:
    return json.dumps(
        {
            "v": 1,
            "type": type_,
            "event_id": str(uuid.uuid4()),
            "session_id": session_id,
            "seq": seq,
            "payload": payload,
        }
    )


async def main() -> int:
    async with httpx.AsyncClient(base_url=BASE, headers=AUTH, timeout=10) as http:
        health = (await http.get("/health/ready")).json()
        assert health["status"] == "ok", health
        me = (await http.get("/v1/me")).json()
        docs = (await http.get("/v1/documents")).json()["items"]
        session = (
            await http.post(
                "/v1/sessions",
                json={
                    "mode": "practice",
                    "role": "Backend engineer",
                    "auto_suggest": True,
                    "document_ids": [d["id"] for d in docs],
                },
            )
        ).json()
        sid = session["id"]
        ticket = (await http.post(f"/v1/sessions/{sid}/connect")).json()
        ws_url = BASE.replace("http", "ws", 1) + ticket["ws_path"]
        t0 = time.monotonic()
        first_token_ms: float | None = None
        async with websockets.connect(ws_url, origin=ORIGIN) as ws:  # type: ignore[arg-type]
            await ws.send(envelope(sid, 1, "session.auth", {"ticket": ticket["ticket"]}))
            await ws.send(
                envelope(
                    sid,
                    2,
                    "question.ask",
                    {"text": "Tell me about a time you disagreed with a PM."},
                )
            )
            completed: list[dict[str, Any]] = []
            detected: list[dict[str, Any]] = []
            started_sim = False
            while len(completed) < 3:
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=20))
                if msg["type"] == "answer.delta" and first_token_ms is None:
                    first_token_ms = (time.monotonic() - t0) * 1000
                if msg["type"] == "answer.completed":
                    completed.append(msg["payload"])
                    if not started_sim:
                        started_sim = True
                        await ws.send(envelope(sid, 3, "session.start", {"sources": ["simulated"]}))
                if msg["type"] == "question.detected" and msg["payload"]["origin"] == "detected":
                    detected.append(msg["payload"])
            await ws.send(envelope(sid, 4, "session.stop", {}))
        first = completed[0]
        assert first["evidence"], "first (behavioral) answer should cite resume evidence"
        assert detected, "simulated interviewer should produce detected questions"
        export = await http.get(f"/v1/sessions/{sid}/export", params={"format": "md"})
        assert export.status_code == 200
        assert "Tell me about a time" in export.text
        print(
            json.dumps(
                {
                    "ok": True,
                    "user": me["display_name"],
                    "provider_mode": me["provider_mode"],
                    "answers_completed": len(completed),
                    "detected_questions": [q["text"][:50] for q in detected],
                    "first_answer_evidence": [e["evidence_id"] for e in first["evidence"]],
                    "client_first_delta_ms": round(first_token_ms or -1, 1),
                    "note": "mock providers; latency is NOT representative of real models",
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
