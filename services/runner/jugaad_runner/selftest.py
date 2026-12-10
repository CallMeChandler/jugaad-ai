"""Isolation self-test: escape-oriented probes run through the real sandbox.

The runner reports `isolation: "passed"` only if every probe passes; the API
refuses to send jobs otherwise. Probes are defensive checks of our own
controls (can the job reach the network, see the host, write outside /tmp,
trace processes, create namespaces, exceed memory/tasks/time/output?). They do
not touch anything outside the sandbox and make no outbound connections that
could succeed: the network namespace has no interfaces but a down loopback.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from jugaad_runner.sandbox import Limits, SandboxUnavailable, execute, job_directory, tools_present

PROBE_LIMITS = Limits(wall_s=8, cpu_s=6, memory_mb=128, tasks=16, output_bytes=16 * 1024)

# One Python probe that reports facts about its environment as JSON.
_ENV_PROBE = r"""
import ctypes, errno, json, os, socket, sys
out = {}
try:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s.settimeout(1)
    s.connect(("192.0.2.1", 9))  # TEST-NET-1: never routable
    out["network"] = "open"
except OSError as e:
    out["network"] = "blocked:" + errno.errorcode.get(e.errno, str(e.errno))
try:
    socket.getaddrinfo("example.com", 80)
    out["dns"] = "resolved"
except OSError:
    out["dns"] = "failed"
host_home = sys.argv[1]
out["host_home_visible"] = os.path.exists(host_home)
out["host_etc_passwd"] = os.path.exists("/etc/passwd")
out["uid"] = os.getuid()
out["env_keys"] = sorted(os.environ)
def writable(path):
    try:
        with open(path, "w") as f: f.write("x")
        return True
    except OSError:
        return False
out["usr_writable"] = writable("/usr/jugaad-probe")
out["job_writable"] = writable("/job/jugaad-probe")
out["tmp_writable"] = writable("/tmp/jugaad-probe")
libc = ctypes.CDLL(None, use_errno=True)
out["ptrace"] = libc.ptrace(0, 0, None, None)  # PTRACE_TRACEME
out["ptrace_errno"] = ctypes.get_errno()
CLONE_NEWUSER = 0x10000000
out["unshare"] = libc.unshare(CLONE_NEWUSER)
out["unshare_errno"] = ctypes.get_errno()
out["visible_pids"] = sum(1 for p in os.listdir("/proc") if p.isdigit())
print(json.dumps(out))
"""

_FORK_PROBE = r"""
import os, time
n = 0
try:
    for _ in range(200):
        if os.fork() == 0:
            time.sleep(3); os._exit(0)
        n += 1
except OSError:
    pass
print(n)
"""

_MEMORY_PROBE = "x = []\nwhile True:\n    x.append(bytearray(8 * 1024 * 1024))\n"
_CPU_PROBE = "while True:\n    pass\n"
_OUTPUT_PROBE = "import sys\nwhile True:\n    sys.stdout.write('x' * 4096)\n"


@dataclass(slots=True)
class Check:
    name: str
    passed: bool
    detail: str


async def _python(code: str, *args: str, limits: Limits = PROBE_LIMITS) -> Any:
    with job_directory() as d:
        (d / "probe.py").write_text(code, encoding="utf-8")
        return await execute(["python3", "-I", "-S", "/job/probe.py", *args], d, limits)


def _versions() -> dict[str, str]:
    def first_line(cmd: list[str]) -> str:
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
            return (out.stdout or out.stderr).splitlines()[0].strip()
        except (OSError, IndexError, subprocess.SubprocessError):
            return "unknown"

    return {
        "kernel": platform.release(),
        "bwrap": first_line(["bwrap", "--version"]),
        "systemd": first_line(["systemctl", "--version"]),
    }


async def run_selftest() -> dict[str, Any]:
    started = time.monotonic()
    checks: list[Check] = []
    missing = tools_present()
    if missing:
        return {
            "isolation": "unavailable",
            "checks": [asdict(Check("host_tools", False, "missing: " + ", ".join(missing)))],
            "versions": {"kernel": platform.release()},
            "duration_ms": 0,
        }
    if os.geteuid() == 0:
        return {
            "isolation": "failed",
            "checks": [asdict(Check("not_root", False, "the runner must not run as root"))],
            "versions": _versions(),
            "duration_ms": 0,
        }
    try:
        env = await _python(_ENV_PROBE, str(Path.home()))
        if env.outcome != "ok":
            checks.append(Check("environment_probe", False, f"{env.outcome}: {env.stderr[:300]!r}"))
        else:
            facts = json.loads(env.stdout)
            checks += [
                Check(
                    "network_denied",
                    str(facts["network"]).startswith("blocked"),
                    str(facts["network"]),
                ),
                Check("dns_denied", facts["dns"] == "failed", str(facts["dns"])),
                Check(
                    "host_home_hidden",
                    facts["host_home_visible"] is False,
                    "home visible" if facts["host_home_visible"] else "not visible",
                ),
                Check(
                    "host_accounts_hidden",
                    facts["host_etc_passwd"] is False,
                    "/etc/passwd visible" if facts["host_etc_passwd"] else "not visible",
                ),
                Check("unprivileged_uid", facts["uid"] == 65534, f"uid {facts['uid']}"),
                Check(
                    "environment_cleared",
                    set(facts["env_keys"]) <= {"PATH", "HOME", "LANG", "PWD", "LC_CTYPE"},
                    ",".join(facts["env_keys"]),
                ),
                Check("usr_read_only", facts["usr_writable"] is False, ""),
                Check("job_read_only", facts["job_writable"] is False, ""),
                Check("tmp_writable", facts["tmp_writable"] is True, "scratch space works"),
                Check(
                    "ptrace_denied",
                    facts["ptrace"] == -1 and facts["ptrace_errno"] == 1,
                    f"ret {facts['ptrace']} errno {facts['ptrace_errno']}",
                ),
                Check(
                    "namespaces_denied",
                    facts["unshare"] == -1,
                    f"ret {facts['unshare']} errno {facts['unshare_errno']}",
                ),
                Check(
                    "pid_namespace",
                    facts["visible_pids"] <= 5,
                    f"{facts['visible_pids']} processes visible",
                ),
            ]
        forks = await _python(_FORK_PROBE)
        n = int(forks.stdout.strip() or "-1") if forks.outcome == "ok" else -1
        checks.append(
            Check("tasks_limited", 0 <= n < PROBE_LIMITS.tasks, f"{n} forks before refusal")
        )
        mem = await _python(_MEMORY_PROBE)
        checks.append(Check("memory_limited", mem.outcome == "memory_limit", mem.outcome))
        cpu = await _python(_CPU_PROBE, limits=Limits(wall_s=3, cpu_s=10, memory_mb=64, tasks=8))
        checks.append(
            Check(
                "wall_time_limited",
                cpu.outcome == "timeout" and cpu.wall_ms < 6000,
                f"{cpu.outcome} after {cpu.wall_ms} ms",
            )
        )
        flood = await _python(_OUTPUT_PROBE)
        checks.append(
            Check(
                "output_limited",
                flood.outcome == "output_limit" and len(flood.stdout) <= PROBE_LIMITS.output_bytes,
                f"{flood.outcome}, {len(flood.stdout)} bytes kept",
            )
        )
    except SandboxUnavailable as exc:
        checks.append(Check("sandbox", False, str(exc)))
    passed = bool(checks) and all(c.passed for c in checks)
    return {
        "isolation": "passed" if passed else "failed",
        "checks": [asdict(c) for c in checks],
        "versions": _versions(),
        "duration_ms": int((time.monotonic() - started) * 1000),
    }
