"""Section-aware chunking and hybrid (keyword + optional embedding) retrieval.

Retrieval is always filtered to the requesting user's selected documents before
ranking (tenant isolation happens in the repository; this module never sees
other users' chunks). Retrieved text is untrusted reference data.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from uuid import UUID, uuid5

from app.storage.models import ChunkRecord

_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#.\-]*")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "if",
        "of",
        "to",
        "in",
        "on",
        "at",
        "for",
        "with",
        "from",
        "by",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "you",
        "your",
        "i",
        "me",
        "my",
        "we",
        "our",
        "they",
        "their",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "what",
        "how",
        "why",
        "when",
        "where",
        "which",
        "who",
        "do",
        "did",
        "does",
        "have",
        "has",
        "had",
        "can",
        "could",
        "would",
        "should",
        "will",
        "tell",
        "about",
        "time",
    ]
)
_CHUNK_NS = UUID("3c8a8f7e-55a4-4f0b-8a1e-0f5b2b1c9d22")

TARGET_TOKENS = 450
MAX_TOKENS = 600
OVERLAP_TOKENS = 60
MAX_RESULTS = 6


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


def approx_token_count(text: str) -> int:
    # ~1.3 tokens/word is a conservative English approximation; real token counts
    # come from the provider's usage report.
    return math.ceil(len(text.split()) * 1.3)


@dataclass(frozen=True, slots=True)
class ParsedSection:
    heading_path: tuple[str, ...]
    text: str
    location: str  # e.g. "page 2" or "section 3"


def sections_from_markdown(text: str) -> list[ParsedSection]:
    out: list[ParsedSection] = []
    path: list[tuple[int, str]] = []
    buf: list[str] = []
    index = 0

    def flush() -> None:
        nonlocal index
        body = "\n".join(buf).strip()
        if body:
            index += 1
            out.append(ParsedSection(tuple(h for _, h in path), body, f"section {index}"))
        buf.clear()

    for line in text.splitlines():
        m = _HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            while path and path[-1][0] >= level:
                path.pop()
            path.append((level, m.group(2)))
        else:
            buf.append(line)
    flush()
    return out


def chunk_sections(
    user_id: UUID, document_id: UUID, sections: list[ParsedSection]
) -> list[ChunkRecord]:
    """Chunk by section; split oversized sections by paragraph with modest overlap."""
    chunks: list[ChunkRecord] = []
    for section in sections:
        label = " › ".join(section.heading_path[-2:]) or "Document"
        paragraphs = [p.strip() for p in re.split(r"\n(?=\s*[-*] )|\n\s*\n", section.text)]
        paragraphs = [p for p in paragraphs if p]
        groups: list[list[str]] = []
        current: list[str] = []
        size = 0
        for p in paragraphs:
            n = approx_token_count(p)
            if current and size + n > MAX_TOKENS:
                groups.append(current)
                # Overlap: carry the last paragraph if it is small.
                tail = current[-1]
                current = [tail] if approx_token_count(tail) <= OVERLAP_TOKENS else []
                size = sum(approx_token_count(x) for x in current)
            current.append(p)
            size += n
        if current:
            groups.append(current)
        for g in groups:
            ordinal = len(chunks)
            chunks.append(
                ChunkRecord(
                    id=uuid5(_CHUNK_NS, f"{document_id}:{ordinal}"),
                    document_id=document_id,
                    user_id=user_id,
                    ordinal=ordinal,
                    section=label,
                    location=section.location,
                    text="\n".join(g),
                )
            )
    return chunks


@dataclass(frozen=True, slots=True)
class Evidence:
    evidence_id: str  # stable, human-readable: "E1", "E2" within one answer
    chunk: ChunkRecord
    score: float
    document_label: str
    url: str | None = None  # deep link for imported sources (GitHub blob at a commit)


def _bm25_scores(query: list[str], docs: list[list[str]]) -> list[float]:
    if not docs:
        return []
    n = len(docs)
    avgdl = sum(len(d) for d in docs) / n or 1.0
    df: Counter[str] = Counter()
    for d in docs:
        df.update(set(d))
    k1, b = 1.4, 0.75
    scores: list[float] = []
    for d in docs:
        tf = Counter(d)
        s = 0.0
        for q in set(query):
            if q not in tf:
                continue
            idf = math.log(1 + (n - df[q] + 0.5) / (df[q] + 0.5))
            s += idf * tf[q] * (k1 + 1) / (tf[q] + k1 * (1 - b + b * len(d) / avgdl))
        scores.append(s)
    return scores


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def retrieve(
    query: str,
    chunks: list[ChunkRecord],
    document_labels: dict[UUID, str],
    query_embedding: list[float] | None = None,
    embedding_model: str | None = None,
    limit: int = MAX_RESULTS,
    min_score: float = 0.5,
) -> list[Evidence]:
    """Hybrid rank: BM25 (normalized) + cosine when embeddings of the same model exist."""
    if not chunks:
        return []
    q = tokens(query)
    bm = _bm25_scores(q, [tokens(c.section + " " + c.text) for c in chunks])
    top = max(bm) if bm else 0.0
    ranked: list[tuple[float, ChunkRecord]] = []
    for score, chunk in zip(bm, chunks, strict=True):
        combined = score
        if (
            query_embedding is not None
            and chunk.embedding is not None
            and chunk.embedding_model == embedding_model
        ):
            # Cosine is rescaled to the BM25 range so pure-semantic matches can still rank.
            combined = 0.5 * score + 0.5 * _cosine(query_embedding, chunk.embedding) * max(top, 1.0)
        if combined >= min_score:
            ranked.append((combined, chunk))
    ranked.sort(key=lambda x: (-x[0], x[1].ordinal))
    seen: set[str] = set()
    out: list[Evidence] = []
    for score, chunk in ranked:
        key = chunk.text.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(
            Evidence(
                evidence_id=f"E{len(out) + 1}",
                chunk=chunk,
                score=round(score, 3),
                document_label=document_labels.get(chunk.document_id, "Document"),
            )
        )
        if len(out) >= limit:
            break
    return out


BACKGROUND_SECTION_HINTS = ("experience", "project", "work", "intern", "employment", "summary")


def background_evidence(
    chunks: list[ChunkRecord],
    document_labels: dict[UUID, str],
    limit: int = 3,
) -> list[Evidence]:
    """Resume context for personal questions that matched nothing (score 0).

    Behavioural questions ("a time you disagreed...") rarely share words with a resume,
    so retrieval returns nothing and the model has no projects to anchor a story on.
    These chunks are background only: the prompt says none of them describes the
    asked-about event, so the model scaffolds around them instead of inventing one.
    """
    resume = [c for c in chunks if document_labels.get(c.document_id) == "Resume"]
    pool = resume or chunks
    hinted = [c for c in pool if any(h in c.section.lower() for h in BACKGROUND_SECTION_HINTS)]
    picked = sorted(hinted or pool, key=lambda c: (str(c.document_id), c.ordinal))[:limit]
    return [
        Evidence(
            evidence_id=f"E{i + 1}",
            chunk=c,
            score=0.0,
            document_label=document_labels.get(c.document_id, "Document"),
        )
        for i, c in enumerate(picked)
    ]


def best_sentence(query: str, text: str) -> tuple[str, float]:
    """Pick the sentence/bullet of `text` with the most query-term overlap."""
    q = set(tokens(query))
    best = ("", 0.0)
    for raw in re.split(r"\n|(?<=[.;])\s+(?=[A-Z])", text):
        s = raw.strip().lstrip("-* ").strip()
        if not s:
            continue
        st = set(tokens(s))
        overlap = len(q & st) / (len(q) or 1)
        if overlap > best[1]:
            best = (s, overlap)
    return best
