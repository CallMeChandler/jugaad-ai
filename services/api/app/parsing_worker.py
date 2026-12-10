"""Isolated document parser process.

Invoked as `python -I -m app.parsing_worker <kind>` with the file bytes on stdin;
prints JSON `{"sections": [{"heading_path": [...], "text": ..., "location": ...}],
"page_count": n}` or `{"error": code}`. The parent applies CPU/memory/time limits
and kills the process on timeout. No network or file access is needed here.
"""

from __future__ import annotations

import io
import json
import sys
from typing import Any

MAX_PAGES = 50
MAX_CHARS = 400_000


def _md_sections(text: str) -> list[dict[str, Any]]:
    from app.ai.retrieval import sections_from_markdown

    return [
        {"heading_path": list(s.heading_path), "text": s.text, "location": s.location}
        for s in sections_from_markdown(text[:MAX_CHARS])
    ]


def parse(kind: str, data: bytes) -> dict[str, Any]:
    if kind in ("md", "txt"):
        text = data.decode("utf-8")
        return {"sections": _md_sections(text), "page_count": None}
    if kind == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return {"error": "encrypted_pdf"}
        if len(reader.pages) > MAX_PAGES:
            return {"error": "too_many_pages"}
        sections: list[dict[str, Any]] = []
        total = 0
        for i, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            total += len(text)
            if total > MAX_CHARS:
                return {"error": "too_much_text"}
            if text:
                sections.append(
                    {"heading_path": [f"Page {i}"], "text": text, "location": f"page {i}"}
                )
        return {"sections": sections, "page_count": len(reader.pages)}
    if kind == "docx":
        import docx

        document = docx.Document(io.BytesIO(data))
        lines: list[str] = []
        for p in document.paragraphs:
            style = (p.style.name or "").lower() if p.style is not None else ""
            text = p.text.strip()
            if not text:
                continue
            if style.startswith("heading"):
                level = style.replace("heading", "").strip()
                hashes = "#" * (int(level) if level.isdigit() and 0 < int(level) < 7 else 2)
                lines.append(f"{hashes} {text}")
            else:
                lines.append(text)
        return {"sections": _md_sections("\n".join(lines)), "page_count": None}
    return {"error": "unsupported_type"}


def main() -> None:
    kind = sys.argv[1] if len(sys.argv) > 1 else ""
    data = sys.stdin.buffer.read()
    try:
        result = parse(kind, data)
    except UnicodeDecodeError:
        result = {"error": "invalid_encoding"}
    except Exception:
        result = {"error": "parse_failed"}
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
