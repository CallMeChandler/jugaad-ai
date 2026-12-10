"""Staging-style SLO run against a running API (mock providers by default).

  uv run python scripts/slo_run.py --base http://127.0.0.1:8000 --sessions 20 --questions 5

Each virtual user opens its own session (distinct mock identities), connects over
the WebSocket, asks questions and measures question->first-text and completion
latency from the client side, plus HTTP error and failure counts. Prints p50/p95
against the PRD engineering targets. With mock providers the numbers measure the
API/transport/storage path only: they are NOT model latency and are labelled so.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
import uuid
from typing import Any

import httpx
import websockets

ORIGIN = "http://127.0.0.1:1420"
QUESTIONS = [
    "What is the difference between a process and a thread?",
    "Tell me about a time you disagreed with a teammate.",
    "How would you design a rate limiter?",
    "Explain eventual consistency.",
    "What happens when you type a URL into a browser?",
]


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


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(p / 100 * (len(ordered) - 1))))
    return ordered[k]


async def user(base: str, idx: int, questions: int, out: dict[str, list[Any]]) -> None:
    auth = {"Authorization": f"Bearer mock-local-dev:slo{idx}"}
    async with httpx.AsyncClient(base_url=base, headers=auth, timeout=15) as http:
        r = await http.post("/v1/sessions", json={"mode": "practice", "role": "Backend engineer"})
        if r.status_code != 201:
            out["http_errors"].append(r.status_code)
            return
        sid = r.json()["id"]
        r = await http.post(f"/v1/sessions/{sid}/connect")
        if r.status_code != 200:
            out["http_errors"].append(r.status_code)
            return
        ticket = r.json()
        ws_url = base.replace("http", "ws", 1) + ticket["ws_path"]
        async with websockets.connect(ws_url, origin=ORIGIN) as ws:  # type: ignore[arg-type]
            seq = 1
            await ws.send(envelope(sid, seq, "session.auth", {"ticket": ticket["ticket"]}))
            for q in range(questions):
                seq += 1
                t0 = time.monotonic()
                first: float | None = None
                await ws.send(
                    envelope(sid, seq, "question.ask", {"text": QUESTIONS[q % len(QUESTIONS)]})
                )
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
                    if msg["type"] == "answer.delta" and first is None:
                        first = (time.monotonic() - t0) * 1000
                    if msg["type"] == "answer.completed":
                        out["first_ms"].append(first if first is not None else float("nan"))
                        out["complete_ms"].append((time.monotonic() - t0) * 1000)
                        break
                    if msg["type"] == "answer.failed":
                        out["failed"].append(msg["payload"]["code"])
                        break
            seq += 1
            await ws.send(envelope(sid, seq, "session.stop", {}))
        await http.delete(f"/v1/sessions/{sid}")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--sessions", type=int, default=20)
    ap.add_argument("--questions", type=int, default=5)
    args = ap.parse_args()
    async with httpx.AsyncClient(base_url=args.base, timeout=10) as http:
        health = (await http.get("/health/ready")).json()
        mode = (await http.get("/health/live")).json()["provider_mode"]
    out: dict[str, list[Any]] = {"first_ms": [], "complete_ms": [], "failed": [], "http_errors": []}
    started = time.monotonic()
    results = await asyncio.gather(
        *(user(args.base, i, args.questions, out) for i in range(args.sessions)),
        return_exceptions=True,
    )
    crashes = [type(r).__name__ for r in results if isinstance(r, BaseException)]
    first = [v for v in out["first_ms"] if v == v]
    total = args.sessions * args.questions
    report = {
        "provider_mode": mode,
        "label": "MOCK providers: transport/API path only, not model latency"
        if mode == "mock"
        else "real providers",
        "storage_check": health["checks"].get("storage"),
        "sessions": args.sessions,
        "questions_per_session": args.questions,
        "answers_completed": len(out["complete_ms"]),
        "answers_expected": total,
        "answers_failed": out["failed"],
        "http_errors": out["http_errors"],
        "client_exceptions": crashes,
        "question_to_first_text_ms": {
            "p50": round(pct(first, 50), 1),
            "p95": round(pct(first, 95), 1),
            "max": round(max(first), 1) if first else None,
        },
        "question_to_complete_ms": {
            "p50": round(pct(out["complete_ms"], 50), 1),
            "p95": round(pct(out["complete_ms"], 95), 1),
        },
        "targets": {"first_text_p95_ms": 2500, "first_text_p50_stretch_ms": 1200},
        "wall_s": round(time.monotonic() - started, 2),
        "mean_first_ms": round(statistics.fmean(first), 1) if first else None,
    }
    ok = (
        len(out["complete_ms"]) == total
        and not crashes
        and not out["http_errors"]
        and pct(first, 95) <= 2500
    )
    report["pass"] = ok
    print(json.dumps(report, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
