#!/usr/bin/env python3
"""Dependency license audit + CycloneDX SBOMs (M11, QA_SECURITY "supply chain").

  python3 scripts/license_audit.py [--out .data/sbom] [--strict]

Reads what is actually installed/locked:
  * JS:     `pnpm licenses list -r --json` (all workspace packages, dev included)
  * Python: package metadata in services/api/.venv and services/runner/.venv
  * Rust:   `cargo metadata --locked` for apps/desktop/src-tauri (resolved graph)

Writes one CycloneDX 1.5 JSON SBOM per ecosystem and prints a policy summary.
Policy (engineering triage, NOT legal advice; counsel reviews before launch):
  allow  - permissive licenses (MIT, Apache-2.0, BSD, ISC, Zlib, ...)
  review - weak copyleft / attribution-heavy (MPL-2.0, LGPL, CC-BY-4.0): allowed
           when used unmodified with notices; listed for the release notice file
  deny   - strong copyleft or unknown (GPL, AGPL, SSPL, no license): exit 1
An SPDX "A OR B" passes if any alternative passes; "A AND B" needs all parts.
Uses only the standard library and the project's own toolchains.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWN = {"jugaad-api", "jugaad-runner", "jugaad-desktop"}

ALLOW = {
    "MIT", "MIT-0", "MIT-CMU", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC",
    "0BSD", "Zlib", "Unlicense", "CC0-1.0", "BSL-1.0", "Unicode-3.0", "Unicode-DFS-2016",
    "PSF-2.0", "Python-2.0", "BlueOak-1.0.0", "CDLA-Permissive-2.0",
    "Apache-2.0 WITH LLVM-exception",
}  # fmt: skip
REVIEW = {"MPL-2.0", "LGPL-2.1-or-later", "LGPL-3.0-or-later", "LGPL-3.0-only", "CC-BY-4.0"}

CLASSIFIER = {
    "MIT License": "MIT",
    "Apache Software License": "Apache-2.0",
    "BSD License": "BSD-3-Clause",
    "ISC License (ISCL)": "ISC",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "Python Software Foundation License": "PSF-2.0",
    "The Unlicense (Unlicense)": "Unlicense",
}

PY_META = r"""
import importlib.metadata as m, json
out = []
for d in m.distributions():
    md = d.metadata
    lic = md.get("License-Expression") or ""
    if not lic:
        cls = [x.split("::")[-1].strip() for x in (md.get_all("Classifier") or [])
               if x.startswith("License ::")]
        lic = " OR ".join(cls)
    if not lic:
        raw = (md.get("License") or "").strip()
        lic = raw if raw and "\n" not in raw and len(raw) < 60 else ""
    out.append({"name": md["Name"], "version": md["Version"], "license": lic})
print(json.dumps(out))
"""


def run(cmd: list[str], cwd: Path) -> str:
    env = {**os.environ, "NO_COLOR": "1"}
    try:
        proc = subprocess.run(  # noqa: S603 - fixed tool argv
            cmd, cwd=cwd, env=env, check=True, capture_output=True, text=True
        )
    except OSError as exc:
        if exc.errno != errno.ENOEXEC:
            raise
        # Shell-script launchers without a shebang (some pnpm installs): run via sh,
        # as an interactive shell would.
        proc = subprocess.run(  # noqa: S603
            ["/bin/sh", *cmd], cwd=cwd, env=env, check=True, capture_output=True, text=True
        )
    return proc.stdout


def normalise(expr: str) -> str:
    expr = expr.strip()
    for k, v in CLASSIFIER.items():
        expr = expr.replace(k, v)
    expr = re.sub(r"\s*/\s*", " OR ", expr)  # legacy "MIT/Apache-2.0"
    return expr


def verdict(expr: str) -> str:
    """allow | review | deny for an SPDX-ish expression."""
    expr = normalise(expr)
    if not expr:
        return "deny"
    rank = {"allow": 0, "review": 1, "deny": 2}

    def term(t: str) -> str:
        t = t.strip().strip("()").strip()
        if t in ALLOW:
            return "allow"
        if t in REVIEW:
            return "review"
        return "deny"

    def and_group(g: str) -> str:
        parts = [p for p in re.split(r"\s+AND\s+", g.strip().strip("()")) if p]
        return max((alt_group(p) if " OR " in p else term(p) for p in parts), key=rank.get)

    def alt_group(g: str) -> str:
        alts = [a for a in re.split(r"\s+OR\s+", g.strip().strip("()")) if a]
        return min((term(a) for a in alts), key=rank.get)

    # Split top-level AND first (parentheses only ever group ORs in practice here).
    top = re.split(r"\s+AND\s+(?![^()]*\))", expr)
    return max((alt_group(p) if " OR " in p else and_group(p) for p in top), key=rank.get)


def js_packages() -> list[dict[str, str]]:
    pnpm = shutil.which("pnpm")
    if not pnpm:
        raise SystemExit("pnpm not found")
    data = json.loads(run([pnpm, "licenses", "list", "-r", "--json"], ROOT))
    out = []
    for lic, pkgs in data.items():
        for p in pkgs:
            for v in p["versions"]:
                out.append({"name": p["name"], "version": v, "license": lic, "purl_type": "npm"})
    return out


def py_packages(service: str) -> list[dict[str, str]]:
    py = ROOT / "services" / service / ".venv" / "bin" / "python"
    if not py.exists():
        raise SystemExit(f"{py} missing: run `uv sync` in services/{service}")
    rows = json.loads(run([str(py), "-I", "-c", PY_META], ROOT))
    return [{**r, "purl_type": "pypi"} for r in rows]


def rust_packages() -> list[dict[str, str]]:
    cargo = shutil.which("cargo")
    if not cargo:
        raise SystemExit("cargo not found (source scripts/toolchain-env.sh)")
    meta = json.loads(
        run(
            [cargo, "metadata", "--format-version", "1", "--locked"],
            ROOT / "apps" / "desktop" / "src-tauri",
        )
    )
    ids = {n["id"] for n in meta["resolve"]["nodes"]}
    return [
        {"name": p["name"], "version": p["version"], "license": p["license"] or "",
         "purl_type": "cargo"}
        for p in meta["packages"]
        if p["id"] in ids
    ]  # fmt: skip


def cyclonedx(name: str, pkgs: list[dict[str, str]]) -> dict[str, object]:
    def component(p: dict[str, str]) -> dict[str, object]:
        purl_name = p["name"].replace("@", "%40") if p["purl_type"] == "npm" else p["name"]
        c: dict[str, object] = {
            "type": "library",
            "name": p["name"],
            "version": p["version"],
            "purl": f"pkg:{p['purl_type']}/{purl_name}@{p['version']}",
        }
        if p["license"]:
            c["licenses"] = [{"expression": normalise(p["license"])}]
        return c

    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
            "component": {"type": "application", "name": name},
            "tools": [{"name": "scripts/license_audit.py"}],
        },
        "components": [component(p) for p in sorted(pkgs, key=lambda p: (p["name"], p["version"]))],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / ".data" / "sbom"))
    ap.add_argument("--strict", action="store_true", help="also fail on 'review' licenses")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sets = {
        "js-workspace": js_packages(),
        "python-api": py_packages("api"),
        "python-runner": py_packages("runner"),
        "rust-desktop": rust_packages(),
    }
    failed = False
    summary: dict[str, object] = {}
    for name, pkgs in sets.items():
        third = [p for p in pkgs if p["name"] not in OWN and not p["name"].startswith("@jugaad/")]
        (out / f"{name}.cdx.json").write_text(
            json.dumps(cyclonedx(name, third), indent=2) + "\n", encoding="utf-8"
        )
        flagged = {"review": [], "deny": []}  # type: dict[str, list[str]]
        for p in third:
            v = verdict(p["license"])
            if v != "allow":
                flagged[v].append(f"{p['name']}@{p['version']} ({p['license'] or 'no license'})")
        summary[name] = {
            "packages": len(third),
            "review": sorted(set(flagged["review"])),
            "deny": sorted(set(flagged["deny"])),
        }
        failed |= bool(flagged["deny"]) or (args.strict and bool(flagged["review"]))
    print(json.dumps(summary, indent=2))
    print(f"SBOMs written to {out}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
