"""Run one untrusted program inside layered isolation.

Layers (each verified by `selftest`):

1. A transient systemd *user* scope with cgroup v2 limits: `MemoryMax`,
   `MemorySwapMax=0`, `TasksMax`, `CPUQuota`. A breach is reported by systemd as
   the scope result (`oom-kill`), and the whole cgroup is killed on timeout.
2. bubblewrap: new user, PID, network, IPC, UTS and cgroup namespaces; no
   further user namespaces; uid/gid 65534 inside; a read-only `/usr`; a fresh
   size-limited tmpfs at `/tmp`; the job directory only (read-only for runs);
   no home, no `/etc` beyond what interpreters need; cleared environment;
   new session (no TIOCSTI into the runner's terminal); dies with the runner.
3. A seccomp deny-list (`seccomp.py`) and rlimits (CPU seconds, file size, open
   files, no core dumps).
4. The runner itself: wall-clock timeout, stdout/stderr byte caps, bounded
   stdin, and no secrets in its own environment (it is a separate process
   started without the API's configuration).

This is an *ordinary* namespace sandbox on a shared kernel. docs/QA_SECURITY.md
says that is not a sufficient boundary for hostile multi-tenant code, so the API
only allows it in local/test environments (see docs/security/RUNNER_REVIEW.md).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import os
import resource
import shutil
import tempfile
import time
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from jugaad_runner import seccomp

Outcome = Literal[
    "ok",
    "runtime_error",
    "timeout",
    "memory_limit",
    "output_limit",
    "killed",
    "sandbox_error",
]

TMPFS_BYTES = 32 * 1024 * 1024
FILE_SIZE_BYTES = 16 * 1024 * 1024
OPEN_FILES = 64


@dataclass(frozen=True, slots=True)
class Limits:
    wall_s: float = 5.0
    cpu_s: int = 5
    memory_mb: int = 256
    tasks: int = 32
    output_bytes: int = 64 * 1024


@dataclass(slots=True)
class ExecResult:
    outcome: Outcome
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    truncated: bool
    wall_ms: int
    detail: str = ""
    extra: dict[str, str] = field(default_factory=dict)


class SandboxUnavailable(RuntimeError):
    pass


def tools_present() -> list[str]:
    """Names of the host tools the sandbox needs but cannot find."""
    missing = [t for t in ("bwrap", "systemd-run", "systemctl") if shutil.which(t) is None]
    if not seccomp.supported():
        missing.append("linux-x86_64")
    return missing


def _root_links() -> list[str]:
    """Recreate the host's /bin, /lib, /lib64, /sbin (symlinks on merged-/usr systems)."""
    args: list[str] = []
    for name in ("bin", "sbin", "lib", "lib64", "lib32"):
        path = Path("/") / name
        if path.is_symlink():
            args += ["--symlink", os.readlink(path), f"/{name}"]
        elif path.is_dir():
            args += ["--ro-bind", str(path), f"/{name}"]
    return args


# Files some interpreters/compilers read from /etc. Nothing secret.
_ETC_FILES = ("ld.so.cache", "ld.so.conf", "alternatives", "java-openjdk", "java")


def bwrap_args(job_dir: Path, *, writable_job: bool, seccomp_fd: int) -> list[str]:
    args = [
        "bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--setenv",
        "PATH",
        "/usr/local/bin:/usr/bin:/bin",
        "--setenv",
        "HOME",
        "/tmp",  # noqa: S108 - the sandbox's own private tmpfs
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--uid",
        "65534",
        "--gid",
        "65534",
        "--hostname",
        "sandbox",
        "--ro-bind",
        "/usr",
        "/usr",
        *_root_links(),
    ]
    for name in _ETC_FILES:
        args += ["--ro-bind-try", f"/etc/{name}", f"/etc/{name}"]
    args += [
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--size",
        str(TMPFS_BYTES),
        "--tmpfs",
        "/tmp",  # noqa: S108
        "--bind" if writable_job else "--ro-bind",
        str(job_dir),
        "/job",
        "--chdir",
        "/tmp",  # noqa: S108
        "--seccomp",
        str(seccomp_fd),
    ]
    return args


def _rlimits(cpu_s: int) -> None:  # pragma: no cover - runs in the child before exec
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_SIZE_BYTES, FILE_SIZE_BYTES))
    resource.setrlimit(resource.RLIMIT_NOFILE, (OPEN_FILES, OPEN_FILES))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


async def _read_capped(
    stream: asyncio.StreamReader, cap: int, overflow: asyncio.Event
) -> tuple[bytes, bool]:
    buf = bytearray()
    truncated = False
    while True:
        chunk = await stream.read(8192)
        if not chunk:
            break
        room = cap - len(buf)
        if room > 0:
            buf += chunk[:room]
        if len(chunk) > room and not truncated:
            truncated = True
            overflow.set()
        # Keep draining (and discarding) until EOF: asyncio's Process.wait() only
        # completes once every pipe is closed, and the job is killed on overflow.
    return bytes(buf), truncated


async def _systemctl(*args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        "systemctl",
        "--user",
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={k: v for k, v in os.environ.items() if k in _SYSTEMD_ENV},
    )
    out, _ = await proc.communicate()
    return out.decode("utf-8", "replace")


# Only what systemd-run/systemctl need to find the user manager.
_SYSTEMD_ENV = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "PATH", "HOME", "USER")


async def execute(
    command: Sequence[str],
    job_dir: Path,
    limits: Limits,
    *,
    stdin: bytes = b"",
    writable_job: bool = False,
) -> ExecResult:
    """Run `command` (paths as seen inside the sandbox) and report the outcome."""
    missing = tools_present()
    if missing:
        raise SandboxUnavailable("missing: " + ", ".join(missing))
    unit = f"jugaad-run-{uuid.uuid4().hex[:16]}"
    filter_fd = os.memfd_create("jugaad-seccomp", 0)
    try:
        os.write(filter_fd, seccomp.build_filter())
        os.lseek(filter_fd, 0, os.SEEK_SET)
        argv = [
            "systemd-run",
            "--user",
            "--scope",
            "--quiet",
            "--unit",
            unit,
            "-p",
            f"MemoryMax={limits.memory_mb}M",
            "-p",
            "MemorySwapMax=0",
            "-p",
            f"TasksMax={limits.tasks}",
            "-p",
            "CPUQuota=100%",
            "--",
            *bwrap_args(job_dir, writable_job=writable_job, seccomp_fd=filter_fd),
            *command,
        ]
        started = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            pass_fds=(filter_fd,),
            env={k: v for k, v in os.environ.items() if k in _SYSTEMD_ENV},
            preexec_fn=functools.partial(_rlimits, limits.cpu_s),
            start_new_session=True,
        )
    finally:
        os.close(filter_fd)

    assert proc.stdin is not None
    assert proc.stdout is not None
    assert proc.stderr is not None
    overflow = asyncio.Event()

    async def feed() -> None:
        assert proc.stdin is not None
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            proc.stdin.write(stdin)
            await proc.stdin.drain()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            proc.stdin.close()

    out_task = asyncio.create_task(_read_capped(proc.stdout, limits.output_bytes, overflow))
    err_task = asyncio.create_task(_read_capped(proc.stderr, limits.output_bytes, overflow))
    feed_task = asyncio.create_task(feed())
    wait_task = asyncio.create_task(proc.wait())
    overflow_task = asyncio.create_task(overflow.wait())
    done, _ = await asyncio.wait(
        {wait_task, overflow_task}, timeout=limits.wall_s, return_when=asyncio.FIRST_COMPLETED
    )
    reason: Outcome | None = None
    if wait_task not in done:
        reason = "output_limit" if overflow.is_set() else "timeout"
        await _kill(proc, unit)
    overflow_task.cancel()
    exit_code = await wait_task
    wall_ms = int((time.monotonic() - started) * 1000)
    stdout, t_out = await out_task
    stderr, t_err = await err_task
    feed_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await feed_task

    scope_result = (await _systemctl("show", "-p", "Result", "--value", f"{unit}.scope")).strip()
    if scope_result and scope_result != "success":
        await _systemctl("reset-failed", f"{unit}.scope")

    truncated = t_out or t_err
    if reason is None:
        if scope_result == "oom-kill":
            reason = "memory_limit"
        elif truncated:
            reason = "output_limit"
        elif exit_code == 0:
            reason = "ok"
        else:
            signal_no = _signal_of(exit_code)
            if signal_no == 24:  # SIGXCPU: RLIMIT_CPU soft limit
                reason = "timeout"
            elif signal_no == 9:  # SIGKILL: RLIMIT_CPU hard limit or the kernel
                reason = "killed"
            else:
                reason = "runtime_error"
    if reason == "runtime_error" and stderr.startswith(b"bwrap:"):
        reason = "sandbox_error"
    return ExecResult(
        outcome=reason,
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        truncated=truncated,
        wall_ms=wall_ms,
        extra={"scope_result": scope_result or "unknown"},
    )


def _signal_of(exit_code: int | None) -> int | None:
    """asyncio reports -N for a signal; bwrap exits 128+N when its child got one."""
    if exit_code is None:
        return None
    if exit_code < 0:
        return -exit_code
    if 128 < exit_code < 160:
        return exit_code - 128
    return None


async def _kill(proc: asyncio.subprocess.Process, unit: str) -> None:
    with contextlib.suppress(ProcessLookupError):
        proc.kill()
    # Everything left in the cgroup (forked children) goes too.
    await _systemctl("kill", "--signal=SIGKILL", f"{unit}.scope")


@contextlib.contextmanager
def job_directory(root: Path | None = None) -> Iterator[Path]:
    """A private (0700) per-job directory, always removed afterwards."""
    path = Path(tempfile.mkdtemp(prefix="jugaad-job-", dir=root))
    try:
        path.chmod(0o700)
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
