"""Soak run (QA_SECURITY "2-hour soak"): sustained sessions against a local API.

  uv run python scripts/soak.py --duration-s 7200 --concurrency 8 \\
      --database-url-env JUGAAD_SOAK_DATABASE_URL --out .data/soak/report.json

Starts its own API process (always MOCK providers, loopback, Postgres storage if a
database URL is supplied via the named environment variable, else memory), then
runs `concurrency` virtual users in a loop until the duration ends. Every 10th
session is abandoned mid-answer (socket dropped, no stop) to exercise disconnect
handling and the janitor. Every `--sample-s` seconds it records the API process's
RSS and CPU time (from /proc, Linux only) and the runtime gauge from /metrics.

The report gives latency and error counts per window plus memory trend. With mock
providers this measures the API/transport/storage path only: NOT model latency,
STT accuracy or provider cost. The leak check is a heuristic (RSS growth after
warm-up), not proof of absence of leaks.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent))
from slo_run import ORIGIN, QUESTIONS, envelope, pct

API_DIR = Path(__file__).resolve().parents[1]
CLK_TCK = os.sysconf("SC_CLK_TCK")
PAGE_WINDOW_S = 600
# Abandoned runtimes are kept for the reconnect grace (120 s) plus the unsaved-
# session TTL (15 min) by design, so memory only plateaus after ~17 minutes.
WARMUP_S = 20 * 60


def proc_sample(pid: int) -> dict[str, float]:
    status = Path(f"/proc/{pid}/status").read_text()
    rss_kb = next(int(line.split()[1]) for line in status.splitlines() if line.startswith("VmRSS"))
    stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    cpu_s = (int(stat[11]) + int(stat[12])) / CLK_TCK  # utime + stime
    fds = len(os.listdir(f"/proc/{pid}/fd"))
    return {"rss_mb": rss_kb / 1024, "cpu_s": cpu_s, "open_fds": fds}


class Stats:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.sessions = 0
        self.abandoned = 0

    def add(self, kind: str, **kw: Any) -> None:
        self.events.append({"t": time.monotonic(), "kind": kind, **kw})


async def one_session(base: str, ident: str, questions: int, abandon: bool, stats: Stats) -> None:
    auth = {"Authorization": f"Bearer mock-local-dev:{ident}"}
    async with httpx.AsyncClient(base_url=base, headers=auth, timeout=15) as http:
        r = await http.post("/v1/sessions", json={"mode": "practice", "role": "Backend engineer"})
        if r.status_code != 201:
            stats.add("http_error", status=r.status_code, step="create")
            return
        sid = r.json()["id"]
        r = await http.post(f"/v1/sessions/{sid}/connect")
        if r.status_code != 200:
            stats.add("http_error", status=r.status_code, step="connect")
            return
        ticket = r.json()
        ws_url = base.replace("http", "ws", 1) + ticket["ws_path"]
        stats.sessions += 1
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
                        if abandon:
                            stats.abandoned += 1
                            return  # drop the socket mid-answer; no stop, no delete
                    if msg["type"] == "answer.completed":
                        stats.add(
                            "answer",
                            first_ms=first,
                            complete_ms=(time.monotonic() - t0) * 1000,
                        )
                        break
                    if msg["type"] == "answer.failed":
                        stats.add("answer_failed", code=msg["payload"]["code"])
                        break
            seq += 1
            await ws.send(envelope(sid, seq, "session.stop", {}))
        r = await http.delete(f"/v1/sessions/{sid}")
        if r.status_code != 204:
            stats.add("http_error", status=r.status_code, step="delete")


async def worker(base: str, idx: int, deadline: float, questions: int, stats: Stats) -> None:
    n = 0
    while time.monotonic() < deadline:
        n += 1
        abandon = n % 10 == 0
        # Every session gets a fresh identity: abandoned ones stay active until the
        # janitor ends them (per-user active-session limit), and reusing one user
        # for two hours exhausts the free plan's monthly token quota.
        ident = f"soak-{'drop' if abandon else 'user'}-{idx}-{n}"
        try:
            await one_session(base, ident, questions, abandon, stats)
        except Exception as exc:  # recorded, the soak continues
            stats.add("client_exception", error=type(exc).__name__)
            await asyncio.sleep(1)


async def scrape_runtimes(http: httpx.AsyncClient) -> float | None:
    r = await http.get("/metrics")
    if r.status_code != 200:
        return None
    for line in r.text.splitlines():
        if line.startswith("jugaad_session_runtimes "):
            return float(line.split()[1])
    return None


async def sampler(
    base: str, pid: int, deadline: float, every: float, samples: list[dict[str, Any]]
) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=10) as http:
        while True:
            s: dict[str, Any] = {"t": time.monotonic(), **proc_sample(pid)}
            s["runtimes"] = await scrape_runtimes(http)
            samples.append(s)
            if time.monotonic() >= deadline:
                return
            await asyncio.sleep(min(every, max(0.0, deadline - time.monotonic())))


def summarise(
    stats: Stats, samples: list[dict[str, Any]], t0: float, args: argparse.Namespace
) -> dict[str, Any]:
    answers = [e for e in stats.events if e["kind"] == "answer"]
    errors = [e for e in stats.events if e["kind"] != "answer"]
    windows = []
    for start in range(0, int(args.duration_s), PAGE_WINDOW_S):
        lo, hi = t0 + start, t0 + start + PAGE_WINDOW_S
        w = [a for a in answers if lo <= a["t"] < hi]
        first = [a["first_ms"] for a in w if a["first_ms"] is not None]
        windows.append(
            {
                "from_min": start // 60,
                "answers": len(w),
                "first_text_p50_ms": round(pct(first, 50), 1) if first else None,
                "first_text_p95_ms": round(pct(first, 95), 1) if first else None,
                "complete_p95_ms": round(pct([a["complete_ms"] for a in w], 95), 1) if w else None,
                "errors": sum(1 for e in errors if lo <= e["t"] < hi),
            }
        )
    first_all = [a["first_ms"] for a in answers if a["first_ms"] is not None]
    rss = [s["rss_mb"] for s in samples]
    warm = [s for s in samples if s["t"] - t0 >= min(WARMUP_S, args.duration_s / 4)]
    growth = (warm[-1]["rss_mb"] - warm[0]["rss_mb"]) if len(warm) >= 2 else 0.0
    cpu_pct = (
        100 * (samples[-1]["cpu_s"] - samples[0]["cpu_s"]) / (samples[-1]["t"] - samples[0]["t"])
        if len(samples) >= 2
        else None
    )
    error_kinds: dict[str, int] = {}
    for e in errors:
        key = f"{e['kind']}:{e.get('status') or e.get('code') or e.get('error')}"
        error_kinds[key] = error_kinds.get(key, 0) + 1
    p95 = pct(first_all, 95) if first_all else float("inf")
    report = {
        "label": "MOCK providers: API/transport/storage path only, not model latency or cost",
        "storage": args.storage_kind,
        "duration_s": args.duration_s,
        "concurrency": args.concurrency,
        "questions_per_session": args.questions,
        "sessions_started": stats.sessions,
        "sessions_abandoned_mid_answer": stats.abandoned,
        "answers_completed": len(answers),
        "errors": error_kinds,
        "first_text_ms": {
            "p50": round(pct(first_all, 50), 1) if first_all else None,
            "p95": round(p95, 1) if first_all else None,
            "max": round(max(first_all), 1) if first_all else None,
        },
        "api_process": {
            "rss_mb_start": round(rss[0], 1) if rss else None,
            "rss_mb_max": round(max(rss), 1) if rss else None,
            "rss_mb_end": round(rss[-1], 1) if rss else None,
            "rss_growth_after_warmup_mb": round(growth, 1),
            "cpu_percent_mean": round(cpu_pct, 1) if cpu_pct is not None else None,
            "open_fds_start": samples[0]["open_fds"] if samples else None,
            "open_fds_end": samples[-1]["open_fds"] if samples else None,
            "runtimes_end": samples[-1]["runtimes"] if samples else None,
        },
        "windows": windows,
        "criteria": {
            "no_errors": not errors,
            "first_text_p95_under_2500_ms": p95 <= 2500,
            "rss_growth_after_warmup_under_64_mb": growth < 64,
        },
    }
    report["pass"] = all(report["criteria"].values())
    return report


def api_env(args: argparse.Namespace) -> dict[str, str]:
    env = {
        **os.environ,
        # Always mock and local, whatever the developer's .env says.
        "JUGAAD_PROVIDER_MODE": "mock",
        "JUGAAD_ENVIRONMENT": "local",
        "JUGAAD_AUTH_MODE": "mock",
        "JUGAAD_CODE_RUNNER": "disabled",
        "JUGAAD_GITHUB": "disabled",
        "JUGAAD_BILLING": "disabled",
        "JUGAAD_MAX_ACTIVE_SESSIONS_GLOBAL": "1000",
    }
    db = os.environ.get(args.database_url_env) if args.database_url_env else None
    env["JUGAAD_STORAGE"] = "postgres" if db else "memory"
    if db:
        env["JUGAAD_DATABASE_URL"] = db
    args.storage_kind = env["JUGAAD_STORAGE"]
    return env


async def run(args: argparse.Namespace, pid: int) -> dict[str, Any] | None:
    base = f"http://127.0.0.1:{args.port}"
    async with httpx.AsyncClient(base_url=base, timeout=2) as http:
        for _ in range(100):
            try:
                if (await http.get("/health/ready")).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.2)
        else:
            return None
    stats = Stats()
    samples: list[dict[str, Any]] = []
    t0 = time.monotonic()
    deadline = t0 + args.duration_s
    await asyncio.gather(
        sampler(base, pid, deadline, args.sample_s, samples),
        *(worker(base, i, deadline, args.questions, stats) for i in range(args.concurrency)),
    )
    async with httpx.AsyncClient(base_url=base, timeout=10) as http:
        samples.append(
            {"t": time.monotonic(), **proc_sample(pid), "runtimes": await scrape_runtimes(http)}
        )
    report = summarise(stats, samples, t0, args)
    report["samples"] = [
        {
            "min": round((s["t"] - t0) / 60, 1),
            "rss_mb": round(s["rss_mb"], 1),
            "open_fds": s["open_fds"],
            "runtimes": s["runtimes"],
        }
        for s in samples
    ]
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration-s", type=float, default=7200)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--questions", type=int, default=4)
    ap.add_argument("--sample-s", type=float, default=30)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument(
        "--database-url-env",
        default=None,
        help="Name of an environment variable holding the Postgres URL (never printed).",
    )
    ap.add_argument("--out", default=".data/soak/report.json")
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app_factory",
        "--factory",
        "--host",
        "127.0.0.1",
        "--port",
        str(args.port),
        "--log-level",
        "warning",
    ]
    with out.with_suffix(".api.log").open("wb") as logf:
        proc = subprocess.Popen(  # noqa: S603 - fixed argv, no user input
            argv, cwd=API_DIR, env=api_env(args), stdout=logf, stderr=subprocess.STDOUT
        )
        try:
            report = asyncio.run(run(args, proc.pid))
        finally:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
    if report is None:
        print("API did not become ready; see the .api.log file", file=sys.stderr)
        return 2
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    summary = {k: v for k, v in report.items() if k not in ("samples", "windows")}
    print(json.dumps(summary, indent=2))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
