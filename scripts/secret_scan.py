#!/usr/bin/env python3
"""Secret scan for source files and built client bundles (release blocker 2).

  python3 scripts/secret_scan.py                 # source (git-visible files only)
  python3 scripts/secret_scan.py --bundles       # also built web/desktop bundles

Source scope is `git ls-files --cached --others --exclude-standard`, so ignored
files (.env, .toolchain, node_modules, virtualenvs) are never opened. Bundle scope
is the built client output (apps/web/.next/static, apps/desktop/dist), which must
contain no credential and no server-only configuration name.

Findings print file:line and the rule name with the match masked; values are
never printed. Exit 1 on any finding.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

RULES: dict[str, re.Pattern[str]] = {
    "openai_key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_]{32,}"),
    "anthropic_key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "github_token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"),
    "stripe_secret": re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"),
    "stripe_webhook_secret": re.compile(r"\bwhsec_[A-Za-z0-9]{16,}"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "slack_token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"),
    "url_with_password": re.compile(r"\b[a-z+]+://[^\s/:@'\"]+:[^\s/@'\"]{6,}@[^\s'\"]+"),
}

# Names of server-only settings: fine in server code and docs, never in a client bundle.
SERVER_ONLY_NAMES = re.compile(
    r"JUGAAD_(?:OPENAI_API_KEY|ANTHROPIC_API_KEY|DEEPGRAM_API_KEY|DATABASE_URL|SECRETS_KEY|"
    r"STRIPE_SECRET_KEY|STRIPE_WEBHOOK_SECRET|GITHUB_CLIENT_SECRET|METRICS_TOKEN|"
    r"MOCK_BILLING_SECRET)"
)

# Passwords that are placeholders on purpose (.env.example, the ephemeral CI database).
PLACEHOLDER_PASSWORDS = {"CHANGE_ME", "ci-only-not-secret"}
_URL_PASSWORD = re.compile(r"://[^\s/:@'\"]+:([^\s/@'\"]+)@")

TEXT_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".json", ".toml", ".yml", ".yaml",
    ".md", ".rs", ".sh", ".txt", ".html", ".css", ".env", ".example", ".ini", ".cfg",
    ".plist", ".conf", ".sql", ".lock", "",
}  # fmt: skip


def mask(s: str) -> str:
    return s[:6] + "…" + f"[{len(s)} chars]"


def source_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],  # noqa: S607
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout.decode()
    return [ROOT / p for p in out.split("\0") if p]


def bundle_files() -> list[Path]:
    dirs = [ROOT / "apps/web/.next/static", ROOT / "apps/desktop/dist"]
    missing = [d for d in dirs if not d.is_dir()]
    if missing:
        names = ", ".join(str(d.relative_to(ROOT)) for d in missing)
        raise SystemExit(f"build the clients first (missing: {names})")
    return [p for d in dirs for p in d.rglob("*") if p.is_file()]


def scan(path: Path, bundle: bool) -> list[str]:
    if path.suffix not in TEXT_SUFFIXES and not bundle:
        return []
    if path.name == ".env" or (path.name.startswith(".env") and path.name != ".env.example"):
        return []  # never read local environment files
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []
    rel = path.relative_to(ROOT)
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        for rule, rx in RULES.items():
            for m in rx.finditer(line):
                pw = _URL_PASSWORD.search(m.group(0)) if rule == "url_with_password" else None
                if pw and pw.group(1) in PLACEHOLDER_PASSWORDS:
                    continue
                found.append(f"{rel}:{n}: {rule}: {mask(m.group(0))}")
        if bundle:
            for m in SERVER_ONLY_NAMES.finditer(line):
                found.append(f"{rel}:{n}: server_only_setting_in_client: {m.group(0)}")
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundles", action="store_true", help="also scan built client bundles")
    args = ap.parse_args()
    files = source_files()
    findings = [f for p in files if p.is_file() for f in scan(p, bundle=False)]
    scanned = len(files)
    if args.bundles:
        bundles = bundle_files()
        findings += [f for p in bundles for f in scan(p, bundle=True)]
        scanned += len(bundles)
    for f in findings:
        print(f)
    print(f"{scanned} files scanned, {len(findings)} finding(s)", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
