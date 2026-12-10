"""Runner service: newline-delimited JSON over a private Unix socket.

    jugaad-runner serve --socket PATH   # socket dir 0700, socket 0600
    jugaad-runner selftest              # print the isolation report and exit

One request per connection: `{"v":1,"op":"health"}`, `{"v":1,"op":"selftest"}` or
`{"v":1,"op":"run","job":{...}}`. The runner refuses jobs until its own
isolation self-test has passed. It never reads the API's configuration, holds
no provider keys or database credentials, and refuses to run as root.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import signal
import stat
import sys
import time
from pathlib import Path
from typing import Any

from jugaad_runner import __version__
from jugaad_runner.jobs import (
    PROTOCOL_VERSION,
    JobError,
    available_languages,
    parse_job,
    run_job,
)
from jugaad_runner.sandbox import SandboxUnavailable
from jugaad_runner.selftest import run_selftest

MAX_REQUEST_BYTES = 256 * 1024
READ_TIMEOUT_S = 10.0
SELFTEST_MIN_INTERVAL_S = 60.0


class Runner:
    def __init__(self, concurrency: int = 2) -> None:
        self.jobs = asyncio.Semaphore(concurrency)
        self.concurrency = concurrency
        self.report: dict[str, Any] = {"isolation": "pending", "checks": []}
        self._selftest_at = 0.0
        self._selftest_lock = asyncio.Lock()

    async def selftest(self, force: bool = False) -> dict[str, Any]:
        async with self._selftest_lock:
            fresh = time.monotonic() - self._selftest_at < SELFTEST_MIN_INTERVAL_S
            if force or not fresh or self.report["isolation"] == "pending":
                self.report = await run_selftest()
                self._selftest_at = time.monotonic()
            return self.report

    def health(self) -> dict[str, Any]:
        return {
            "v": PROTOCOL_VERSION,
            "ok": True,
            "version": __version__,
            "isolation": self.report.get("isolation", "pending"),
            "languages": available_languages(),
            "concurrency": self.concurrency,
            "checks": self.report.get("checks", []),
            "versions": self.report.get("versions", {}),
        }

    async def handle(self, request: Any) -> dict[str, Any]:
        if not isinstance(request, dict) or request.get("v") != PROTOCOL_VERSION:
            return {"v": PROTOCOL_VERSION, "error": "bad_request", "message": "unsupported request"}
        op = request.get("op")
        if op == "health":
            return self.health()
        if op == "selftest":
            await self.selftest()
            return self.health()
        if op != "run":
            return {"v": PROTOCOL_VERSION, "error": "bad_request", "message": "unknown op"}
        if self.report.get("isolation") != "passed":
            return {
                "v": PROTOCOL_VERSION,
                "error": "isolation_not_verified",
                "message": "The sandbox self-test has not passed; nothing was run.",
            }
        try:
            job = parse_job(request.get("job"))
        except JobError as exc:
            return {"v": PROTOCOL_VERSION, "error": "invalid_job", "message": str(exc)}
        async with self.jobs:
            try:
                return await run_job(job)
            except SandboxUnavailable as exc:
                return {"v": PROTOCOL_VERSION, "error": "sandbox_unavailable", "message": str(exc)}

    async def serve_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), READ_TIMEOUT_S)
            if len(line) > MAX_REQUEST_BYTES or not line.endswith(b"\n"):
                response: dict[str, Any] = {
                    "v": PROTOCOL_VERSION,
                    "error": "bad_request",
                    "message": "request too large or incomplete",
                }
            else:
                try:
                    request = json.loads(line)
                except json.JSONDecodeError:
                    request = None
                response = await self.handle(request)
            writer.write(json.dumps(response, separators=(",", ":")).encode() + b"\n")
            await writer.drain()
        except (TimeoutError, ConnectionError, asyncio.LimitOverrunError, ValueError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()


def _prepare_socket(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    if path.exists() or path.is_symlink():
        if not stat.S_ISSOCK(path.lstat().st_mode):
            raise SystemExit(f"refusing to replace non-socket {path}")
        path.unlink()


async def serve(socket_path: Path, concurrency: int) -> None:
    if os.geteuid() == 0:
        raise SystemExit("jugaad-runner must not run as root")
    runner = Runner(concurrency)
    report = await runner.selftest(force=True)
    print(
        json.dumps({"event": "selftest", "isolation": report["isolation"]}),
        file=sys.stderr,
        flush=True,
    )
    _prepare_socket(socket_path)
    old_umask = os.umask(0o177)
    try:
        server = await asyncio.start_unix_server(
            runner.serve_connection, path=str(socket_path), limit=MAX_REQUEST_BYTES + 1
        )
    finally:
        os.umask(old_umask)
    await asyncio.to_thread(socket_path.chmod, 0o600)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    async with server:
        print(json.dumps({"event": "listening", "socket": str(socket_path)}), file=sys.stderr)
        await stop.wait()
    with contextlib.suppress(FileNotFoundError):
        await asyncio.to_thread(socket_path.unlink)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="jugaad-runner")
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--socket", required=True, type=Path)
    s.add_argument("--concurrency", type=int, default=2, choices=range(1, 9))
    sub.add_parser("selftest")
    args = parser.parse_args(argv)
    if args.cmd == "selftest":
        report = asyncio.run(run_selftest())
        print(json.dumps(report, indent=2))
        raise SystemExit(0 if report["isolation"] == "passed" else 1)
    asyncio.run(serve(args.socket, args.concurrency))


if __name__ == "__main__":
    main()
