"""Turn streamed markdown into structured answer sections and evidence references."""

from __future__ import annotations

import re

from app.ai.retrieval import Evidence
from app.contracts.common import AnswerStyle, QuestionKind
from app.contracts.events import AnswerSection, EvidenceRef

_H2 = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_CITE = re.compile(r"\[(E\d{1,2})\]")

_HEADING_KINDS: list[tuple[str, str]] = [
    ("star", "star"),
    ("clarif", "clarify"),
    ("requirement", "clarify"),
    ("assumption", "clarify"),
    ("approach", "approach"),
    ("code", "code"),
    ("complexity", "complexity"),
    ("edge", "edge_cases"),
    ("test", "tests"),
    ("design", "design"),
    ("component", "design"),
    ("architecture", "design"),
    ("data flow", "design"),
    ("data model", "design"),
    ("storage", "design"),
    ("api", "design"),
    ("tradeoff", "tradeoffs"),
    ("trade-off", "tradeoffs"),
    ("failure", "tradeoffs"),
    ("bottleneck", "tradeoffs"),
    ("scal", "tradeoffs"),
    ("walkthrough", "detail"),
    ("talking", "talking_points"),
    ("metric", "detail"),
    ("example", "detail"),
    ("detail", "detail"),
]


def _kind_for(title: str) -> str:
    t = title.lower()
    for needle, kind in _HEADING_KINDS:
        if needle in t:
            return kind
    return "detail"


def split_sections(markdown: str) -> list[AnswerSection]:
    sections: list[AnswerSection] = []
    matches = list(_H2.finditer(markdown))
    head = markdown[: matches[0].start()] if matches else markdown
    if head.strip():
        sections.append(AnswerSection(kind="summary", title="Answer", markdown=head.strip()))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(markdown)
        body = markdown[m.end() : end].strip()
        if body:
            sections.append(
                AnswerSection(
                    kind=_kind_for(m.group(1)),
                    title=m.group(1)[:80],
                    markdown=body,
                )
            )
    return sections


def cited_evidence(markdown: str, evidence: list[Evidence]) -> list[EvidenceRef]:
    cited = set(_CITE.findall(markdown))
    return [
        EvidenceRef(
            evidence_id=e.evidence_id,
            label=f"{e.document_label} — {e.chunk.section}",
            document_id=e.chunk.document_id,
            location=e.chunk.location,
            url=e.url,
        )
        for e in evidence
        if e.evidence_id in cited
    ]


def missing_evidence_notes(
    kind: QuestionKind,
    style: AnswerStyle,
    evidence: list[Evidence],
    cited: list[EvidenceRef],
    *,
    background: bool = False,
) -> list[str]:
    notes: list[str] = []
    personal = kind in (QuestionKind.BEHAVIORAL, QuestionKind.PERSONAL) or style == AnswerStyle.STAR
    if personal and background:
        notes.append(
            "No document describes this situation. The answer is a scaffold around your "
            "documented projects — fill the [blanks] with a real example."
        )
    elif personal and not evidence:
        notes.append(
            "No matching experience found in your selected documents — use your own real example."
        )
    elif personal and not cited:
        notes.append("The answer did not cite any profile evidence; verify every personal claim.")
    # Citations of evidence IDs that were never provided are a grounding failure.
    return notes


def invalid_citations(markdown: str, evidence: list[Evidence]) -> list[str]:
    known = {e.evidence_id for e in evidence}
    return sorted(set(_CITE.findall(markdown)) - known)
