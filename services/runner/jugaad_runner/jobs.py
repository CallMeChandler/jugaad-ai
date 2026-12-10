"""Language definitions, request validation and job execution.

A job is the user's own source plus up to `MAX_TESTS` stdin → expected-stdout
cases. Compiled languages compile once (in the sandbox, job directory writable),
then every case runs in a fresh sandbox with the job directory read-only.
Nothing in a job is ever fetched from the network or evaluated outside the
sandbox. Results are bounded.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from jugaad_runner.sandbox import ExecResult, Limits, execute, job_directory

PROTOCOL_VERSION = 1
MAX_CODE_BYTES = 64 * 1024
MAX_TESTS = 10
MAX_STDIN_BYTES = 16 * 1024
MAX_EXPECTED_BYTES = 16 * 1024
MAX_NAME = 60
RESULT_TEXT_BYTES = 8 * 1024

Language = Literal["python", "javascript", "cpp", "java"]


@dataclass(frozen=True, slots=True)
class LanguageSpec:
    name: Language
    filename: str
    binaries: tuple[str, ...]
    compile: tuple[str, ...] | None
    run: tuple[str, ...]
    run_limits: Limits
    compile_limits: Limits | None = None


LANGUAGES: dict[str, LanguageSpec] = {
    "python": LanguageSpec(
        "python",
        "main.py",
        ("python3",),
        None,
        ("python3", "-I", "-S", "/job/main.py"),
        Limits(wall_s=5, cpu_s=4, memory_mb=256, tasks=16),
    ),
    "javascript": LanguageSpec(
        "javascript",
        "main.js",
        ("node",),
        None,
        ("node", "--max-old-space-size=192", "/job/main.js"),
        Limits(wall_s=5, cpu_s=4, memory_mb=384, tasks=32),
    ),
    "cpp": LanguageSpec(
        "cpp",
        "main.cpp",
        ("g++",),
        ("g++", "-std=c++20", "-O2", "-pipe", "-o", "/job/a.out", "/job/main.cpp"),
        ("/job/a.out",),
        Limits(wall_s=5, cpu_s=4, memory_mb=256, tasks=16),
        Limits(wall_s=30, cpu_s=25, memory_mb=1024, tasks=32),
    ),
    "java": LanguageSpec(
        "java",
        "Main.java",
        ("javac", "java"),
        ("javac", "-d", "/job/classes", "/job/Main.java"),
        ("java", "-Xmx192m", "-Xss16m", "-XX:+UseSerialGC", "-cp", "/job/classes", "Main"),
        Limits(wall_s=8, cpu_s=6, memory_mb=512, tasks=64),
        Limits(wall_s=30, cpu_s=25, memory_mb=1024, tasks=64),
    ),
}


class JobError(ValueError):
    """The request is invalid (reported to the caller; nothing was run)."""


@dataclass(frozen=True, slots=True)
class TestCase:
    name: str
    stdin: str
    expected_stdout: str | None


@dataclass(frozen=True, slots=True)
class Job:
    language: LanguageSpec
    code: str
    tests: tuple[TestCase, ...]


def available_languages() -> list[str]:
    return [
        name
        for name, spec in LANGUAGES.items()
        if all(shutil.which(b) is not None for b in spec.binaries)
    ]


_NAME = re.compile(r"^[\w .,:()#/-]{1,60}$")


def parse_job(raw: Any) -> Job:
    if not isinstance(raw, dict):
        raise JobError("job must be an object")
    allowed = {"language", "code", "tests"}
    extra = set(raw) - allowed
    if extra:
        raise JobError("unknown fields: " + ", ".join(sorted(extra)))
    language = raw.get("language")
    if language not in LANGUAGES:
        raise JobError("unsupported language")
    if language not in available_languages():
        raise JobError(f"{language} is not installed on this runner")
    code = raw.get("code")
    if not isinstance(code, str) or not code.strip():
        raise JobError("code is required")
    if len(code.encode()) > MAX_CODE_BYTES:
        raise JobError("code is limited to 64 KB")
    if "\x00" in code:
        raise JobError("code must not contain NUL bytes")
    if language == "java" and not re.search(r"\bclass\s+Main\b", code):
        raise JobError("Java code must define a class named Main")
    tests_raw = raw.get("tests", [])
    if not isinstance(tests_raw, list) or len(tests_raw) > MAX_TESTS:
        raise JobError(f"at most {MAX_TESTS} tests")
    tests: list[TestCase] = []
    for i, t in enumerate(tests_raw):
        if not isinstance(t, dict) or set(t) - {"name", "stdin", "expected_stdout"}:
            raise JobError(f"test {i + 1} is malformed")
        name = t.get("name") or f"Test {i + 1}"
        stdin = t.get("stdin", "")
        expected = t.get("expected_stdout")
        if not isinstance(name, str) or not _NAME.match(name):
            raise JobError(f"test {i + 1} has an invalid name")
        if not isinstance(stdin, str) or len(stdin.encode()) > MAX_STDIN_BYTES:
            raise JobError(f"test {i + 1}: stdin is limited to 16 KB")
        if expected is not None and (
            not isinstance(expected, str) or len(expected.encode()) > MAX_EXPECTED_BYTES
        ):
            raise JobError(f"test {i + 1}: expected output is limited to 16 KB")
        tests.append(TestCase(name[:MAX_NAME], stdin, expected))
    if not tests:
        tests.append(TestCase("Run", "", None))
    return Job(LANGUAGES[language], code, tuple(tests))


def normalise_output(text: str) -> str:
    """Compare ignoring trailing spaces on each line and trailing blank lines."""
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def _text(data: bytes) -> str:
    clipped = data[:RESULT_TEXT_BYTES]
    return clipped.decode("utf-8", "replace")


TestStatus = Literal[
    "passed",
    "failed",
    "completed",
    "runtime_error",
    "timeout",
    "memory_limit",
    "output_limit",
    "killed",
    "sandbox_error",
]


def _test_status(result: ExecResult, expected: str | None) -> TestStatus:
    if result.outcome != "ok":
        return result.outcome
    if expected is None:
        return "completed"
    actual = normalise_output(result.stdout.decode("utf-8", "replace"))
    return "passed" if actual == normalise_output(expected) else "failed"


async def run_job(job: Job, work_root: Path | None = None) -> dict[str, Any]:
    spec = job.language
    runner_ms = 0
    with job_directory(work_root) as job_dir:
        (job_dir / spec.filename).write_text(job.code, encoding="utf-8")
        compile_out: dict[str, Any] | None = None
        if spec.compile is not None:
            assert spec.compile_limits is not None
            compiled = await execute(spec.compile, job_dir, spec.compile_limits, writable_job=True)
            runner_ms += compiled.wall_ms
            compile_out = {
                "status": "ok" if compiled.outcome == "ok" else compiled.outcome,
                "stderr": _text(compiled.stderr),
                "wall_ms": compiled.wall_ms,
            }
            if compiled.outcome != "ok":
                status = "compile_error" if compiled.outcome == "runtime_error" else "error"
                return {
                    "v": PROTOCOL_VERSION,
                    "status": status,
                    "language": spec.name,
                    "compile": compile_out,
                    "tests": [],
                    "runner_ms": runner_ms,
                }
        tests_out: list[dict[str, Any]] = []
        for case in job.tests:
            result = await execute(
                spec.run, job_dir, spec.run_limits, stdin=case.stdin.encode("utf-8")
            )
            runner_ms += result.wall_ms
            tests_out.append(
                {
                    "name": case.name,
                    "status": _test_status(result, case.expected_stdout),
                    "exit_code": result.exit_code,
                    "stdout": _text(result.stdout),
                    "stderr": _text(result.stderr),
                    "truncated": result.truncated or len(result.stdout) > RESULT_TEXT_BYTES,
                    "wall_ms": result.wall_ms,
                    "expected_stdout": case.expected_stdout,
                }
            )
    graded = [t for t in tests_out if t["expected_stdout"] is not None]
    if any(t["status"] == "sandbox_error" for t in tests_out):
        overall = "error"
    elif graded:
        overall = "passed" if all(t["status"] == "passed" for t in graded) else "failed"
    else:
        overall = "completed" if all(t["status"] == "completed" for t in tests_out) else "failed"
    return {
        "v": PROTOCOL_VERSION,
        "status": overall,
        "language": spec.name,
        "compile": compile_out,
        "tests": tests_out,
        "runner_ms": runner_ms,
    }
