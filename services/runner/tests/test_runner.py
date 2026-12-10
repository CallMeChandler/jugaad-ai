from __future__ import annotations

import asyncio
import json
import re
import struct
from pathlib import Path
from typing import Any

import pytest

from jugaad_runner import seccomp
from jugaad_runner.jobs import (
    JobError,
    available_languages,
    normalise_output,
    parse_job,
    run_job,
)
from jugaad_runner.sandbox import tools_present
from jugaad_runner.server import Runner, serve

HEADER = Path("/usr/include/asm/unistd_64.h")
SANDBOX = not tools_present()
needs_sandbox = pytest.mark.skipif(not SANDBOX, reason="bwrap/systemd user scope unavailable")


# ------------------------------------------------------------------ pure units


@pytest.mark.skipif(not HEADER.exists(), reason="kernel headers not installed")
def test_seccomp_numbers_match_the_kernel_header() -> None:
    text = HEADER.read_text()
    for name, nr in seccomp.DENIED_X86_64.items():
        m = re.search(rf"#define __NR_{name}\s+(\d+)\b", text)
        assert m is not None, name
        assert int(m.group(1)) == nr, name


@pytest.mark.skipif(not seccomp.supported(), reason="x86_64 Linux only")
def test_seccomp_program_shape() -> None:
    prog = seccomp.build_filter()
    assert len(prog) % 8 == 0
    insns = [struct.unpack("=HBBI", prog[i : i + 8]) for i in range(0, len(prog), 8)]
    # arch check first, allow and EPERM returns last
    assert insns[0] == (seccomp.BPF_LD_W_ABS, 0, 0, seccomp.OFF_ARCH)
    assert insns[-2] == (seccomp.BPF_RET_K, 0, 0, seccomp.SECCOMP_RET_ALLOW)
    assert insns[-1] == (seccomp.BPF_RET_K, 0, 0, seccomp.SECCOMP_RET_ERRNO | seccomp.EPERM)
    # every JEQ on a syscall number lands exactly on the EPERM return
    for pc, (code, jt, _, k) in enumerate(insns):
        if code == seccomp.BPF_JEQ_K and k in seccomp.DENIED_X86_64.values():
            assert pc + 1 + jt == len(insns) - 1


def test_output_normalisation() -> None:
    assert normalise_output("1 2  \n3\r\n\n\n") == "1 2\n3"
    assert normalise_output("") == ""


@pytest.mark.parametrize(
    ("job", "message"),
    [
        ({"language": "cobol", "code": "x"}, "unsupported"),
        ({"language": "python", "code": "  "}, "required"),
        ({"language": "python", "code": "x" * 70_000}, "64 KB"),
        ({"language": "python", "code": "print(1)", "tests": [{}] * 11}, "at most"),
        ({"language": "python", "code": "print(1)", "evil": True}, "unknown fields"),
        (
            {"language": "python", "code": "print(1)", "tests": [{"stdin": "x" * 20_000}]},
            "16 KB",
        ),
        ({"language": "python", "code": "a\x00b"}, "NUL"),
    ],
)
def test_invalid_jobs_are_rejected(job: dict[str, Any], message: str) -> None:
    with pytest.raises(JobError, match=message):
        parse_job(job)


@pytest.mark.skipif("java" not in available_languages(), reason="java not installed")
def test_java_needs_main_class() -> None:
    with pytest.raises(JobError, match="class named Main"):
        parse_job({"language": "java", "code": "class Foo {}"})


# ------------------------------------------------------------------ real sandbox

SUM_PY = "import sys\nprint(sum(int(x) for x in sys.stdin.read().split()))\n"


@needs_sandbox
async def test_python_tests_pass_and_fail() -> None:
    job = parse_job(
        {
            "language": "python",
            "code": SUM_PY,
            "tests": [
                {"name": "small", "stdin": "1 2 3", "expected_stdout": "6\n"},
                {"name": "wrong", "stdin": "1 1", "expected_stdout": "3"},
            ],
        }
    )
    result = await run_job(job)
    assert result["status"] == "failed"
    assert [t["status"] for t in result["tests"]] == ["passed", "failed"]
    assert result["tests"][1]["stdout"] == "2\n"


@needs_sandbox
async def test_runtime_error_reports_stderr() -> None:
    result = await run_job(parse_job({"language": "python", "code": "raise SystemExit(3)"}))
    assert result["tests"][0]["status"] == "runtime_error"
    assert result["tests"][0]["exit_code"] == 3


@needs_sandbox
async def test_infinite_loop_times_out() -> None:
    result = await run_job(parse_job({"language": "python", "code": "while True: pass"}))
    assert result["tests"][0]["status"] in ("timeout", "killed")
    assert result["status"] == "failed"


@needs_sandbox
async def test_network_is_unreachable_from_user_code() -> None:
    code = (
        "import socket\ntry:\n    socket.create_connection(('192.0.2.1', 80), 1)\n"
        "    print('open')\nexcept OSError as e:\n    print('blocked')\n"
    )
    result = await run_job(parse_job({"language": "python", "code": code}))
    assert result["tests"][0]["stdout"].strip() == "blocked"


@needs_sandbox
@pytest.mark.skipif("cpp" not in available_languages(), reason="g++ not installed")
async def test_cpp_compiles_and_runs_and_reports_compile_errors() -> None:
    ok = await run_job(
        parse_job(
            {
                "language": "cpp",
                "code": "#include <iostream>\nint main(){int a,b;std::cin>>a>>b;"
                "std::cout<<a+b<<'\\n';}",
                "tests": [{"stdin": "2 40", "expected_stdout": "42"}],
            }
        )
    )
    assert ok["status"] == "passed", ok
    bad = await run_job(parse_job({"language": "cpp", "code": "int main( {"}))
    assert bad["status"] == "compile_error"
    assert "error" in bad["compile"]["stderr"]


@needs_sandbox
@pytest.mark.skipif("javascript" not in available_languages(), reason="node not installed")
async def test_javascript_runs() -> None:
    result = await run_job(
        parse_job(
            {
                "language": "javascript",
                "code": "console.log([3,1,2].sort().join(','))",
                "tests": [{"expected_stdout": "1,2,3"}],
            }
        )
    )
    assert result["status"] == "passed", result


@needs_sandbox
@pytest.mark.skipif("java" not in available_languages(), reason="java not installed")
async def test_java_runs() -> None:
    code = "public class Main { public static void main(String[] a) { System.out.println(7); } }"
    result = await run_job(
        parse_job({"language": "java", "code": code, "tests": [{"expected_stdout": "7"}]})
    )
    assert result["status"] == "passed", result


@needs_sandbox
async def test_server_refuses_jobs_until_selftest_passes_then_runs(tmp_path: Path) -> None:
    runner = Runner()
    job = {"v": 1, "op": "run", "job": {"language": "python", "code": "print(1)"}}
    refused = await runner.handle(job)
    assert refused["error"] == "isolation_not_verified"
    report = await runner.selftest(force=True)
    assert report["isolation"] == "passed", report
    done = await runner.handle(job)
    assert done["status"] == "completed"


@needs_sandbox
async def test_unix_socket_protocol(tmp_path: Path) -> None:
    sock = tmp_path / "rt" / "runner.sock"
    task = asyncio.create_task(serve(sock, 1))
    for _ in range(200):
        if sock.exists():
            break
        await asyncio.sleep(0.05)
    try:
        assert oct(sock.stat().st_mode & 0o777) == "0o600"
        assert oct(sock.parent.stat().st_mode & 0o777) == "0o700"

        async def call(payload: bytes) -> dict[str, Any]:
            r, w = await asyncio.open_unix_connection(str(sock))
            w.write(payload)
            await w.drain()
            line = await r.readline()
            w.close()
            return json.loads(line)  # type: ignore[no-any-return]

        health = await call(b'{"v":1,"op":"health"}\n')
        assert health["isolation"] == "passed"
        assert "python" in health["languages"]
        assert (await call(b"not json\n"))["error"] == "bad_request"
        bad = await call(b'{"v":1,"op":"run","job":{"language":"python","code":""}}\n')
        assert bad["error"] == "invalid_job"
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@needs_sandbox
async def test_output_flood_is_capped_and_the_job_ends() -> None:
    """Regression: a capped reader that stopped draining hung Process.wait()."""
    code = "import sys\nwhile True:\n    sys.stdout.write('y' * 4096)\n"
    result = await asyncio.wait_for(
        run_job(parse_job({"language": "python", "code": code})), timeout=30
    )
    test = result["tests"][0]
    assert test["status"] == "output_limit"
    assert test["truncated"] is True
