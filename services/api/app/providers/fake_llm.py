"""Deterministic offline LLM used in mock mode and tests.

It does not generate language. It streams fixture answers or assembles answers
*only* from retrieved profile evidence, so it can never invent candidate facts.
All output is labelled `mock-fixture-llm` in the UI.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator

from app.ai.context import QUERY_EXPANSION, AnswerContext, build_messages
from app.ai.retrieval import approx_token_count, best_sentence, tokens
from app.contracts.common import AnswerStyle, ProviderMode, QuestionKind
from app.fixtures import canned_answers, question_bank
from app.providers.base import LLMEvent, ProviderError, TextDelta, UsageReport

_PIECE = re.compile(r"\S+\s*|\s+")
_NUMBERS = re.compile(
    r"[^,;.]*\b\d[\d,.]*\s*(?:%|ms|s|hours?|minutes?|per\s+\w+|x)?[^,;.]*", re.IGNORECASE
)


def match_bank(question: str) -> tuple[str | None, float]:
    q = set(tokens(question))
    best: tuple[str | None, float] = (None, 0.0)
    for item in question_bank():
        t = set(tokens(item.text))
        if not q or not t:
            continue
        shared = len(q & t)
        if shared < 2:
            continue
        # Overlap coefficient: tolerant of short paraphrases of a longer bank question.
        score = shared / min(len(q), len(t))
        if score > best[1]:
            best = (item.id, score)
    return best


class FakeLLM:
    name = "mock"
    mode = ProviderMode.MOCK

    def __init__(self, delay_ms: int = 18) -> None:
        self.delay_ms = delay_ms
        # Test hooks: fail the next N streams with this error.
        self.fail_next = 0
        self.fail_error = ProviderError("provider_unavailable", "Mock failure", retryable=True)
        self.fail_after_pieces: int | None = None

    def model_label(self, ctx: AnswerContext) -> str:
        return "mock-fixture-llm"

    def model_id(self, ctx: AnswerContext) -> str:
        return "mock"

    async def aclose(self) -> None:
        return None

    def compose(self, ctx: AnswerContext) -> str:
        body = self._compose_text(ctx)
        if ctx.image is None:
            return body
        return (
            f"_Mock mode cannot read images. A {ctx.image.width}x{ctx.image.height} screenshot "
            "was attached but not analyzed; paste the problem text into the question, or enable "
            "real mode with JUGAAD_OPENAI_VISION_MODEL._\n\n" + body
        )

    def _compose_text(self, ctx: AnswerContext) -> str:
        if ctx.question.strip().lower().rstrip("?.") == "draw a sample chart of api requests":
            return canned_answers()["sample-api-request-chart"]
        if ctx.style == AnswerStyle.STAR or ctx.kind in (
            QuestionKind.BEHAVIORAL,
            QuestionKind.PERSONAL,
        ):
            return self._grounded(ctx)
        bank_id, score = match_bank(ctx.question)
        canned = canned_answers().get(bank_id or "") if score >= 0.6 else None
        if canned:
            if ctx.style == AnswerStyle.CODE and ctx.code_language != "python":
                canned = (
                    f"_Mock fixtures include Python only; a real model would answer in "
                    f"{ctx.code_language}._\n\n" + canned
                )
            return canned
        return self._generic(ctx)

    def _grounded(self, ctx: AnswerContext) -> str:
        best: tuple[str, float, str] = ("", 0.0, "")
        query = ctx.question + " " + QUERY_EXPANSION.get(ctx.kind, "")
        for ev in ctx.evidence:
            sentence, overlap = best_sentence(query, ev.chunk.text)
            if overlap > best[1]:
                best = (sentence, overlap, ev.evidence_id)
        sentence, _, eid = best
        if not sentence:
            return (
                "No matching experience was found in your selected documents, so this outline "
                "has no facts filled in. Use a real example of your own.\n\n"
                "## STAR\n"
                "- **Situation:** _Where and when — from your own experience._\n"
                "- **Task:** _What you were responsible for._\n"
                "- **Action:** _What you did, step by step (use “I”, not “we”)._\n"
                "- **Result:** _A measurable outcome, and what you learned._\n\n"
                "## Clarify\n"
                "- Add a resume or notes in Knowledge and select them for this session to get "
                "grounded suggestions.\n"
            )
        ev = next(e for e in ctx.evidence if e.evidence_id == eid)
        situation = ev.chunk.section
        numbers = [m.group(0).strip() for m in _NUMBERS.finditer(sentence) if m.group(0).strip()]
        result = (
            f"{numbers[-1]} [{eid}]"
            if numbers
            else "_Add the measurable result — it is not stated in your documents._"
        )
        if ctx.kind == QuestionKind.PERSONAL:
            others = [
                (best_sentence(query, e.chunk.text)[0], e.evidence_id)
                for e in ctx.evidence
                if e.evidence_id != eid
            ]
            extra = next(((s, i) for s, i in others if s), None)
            lines = [f"Lead with your current focus: {sentence} [{eid}]", ""]
            lines.append("## Talking points")
            lines.append(f"- Present: {sentence} [{eid}]")
            if extra:
                lines.append(f"- Highlight: {extra[0]} [{extra[1]}]")
            lines.append("- Close with why this role fits — _in your own words; not in documents_.")
            return "\n".join(lines) + "\n"
        return (
            f"Use this example from your documents: {sentence} [{eid}]\n\n"
            "## STAR\n"
            f"- **Situation:** {situation} [{eid}]\n"
            "- **Task:** _State what you were responsible for — not stated in your documents._\n"
            f"- **Action:** {sentence} [{eid}]\n"
            f"- **Result:** {result}\n\n"
            "## Clarify\n"
            "- Confirm each detail is accurate; add only facts that are true.\n"
            "- Prepare one sentence on what you would do differently.\n"
        )

    def _generic(self, ctx: AnswerContext) -> str:
        return (
            "Mock mode has no fixture answer for this question — below is a structural outline, "
            "not a model-generated answer.\n\n"
            "## Clarify\n"
            "- Restate the question and confirm scope and constraints.\n\n"
            "## Approach\n"
            "- Start with the simplest correct idea, then improve it.\n"
            "- Name the main tradeoff explicitly.\n\n"
            "## Detail\n"
            "- Enable real provider mode (see README) for a model-generated answer.\n"
        )

    async def stream(self, ctx: AnswerContext) -> AsyncIterator[LLMEvent]:
        if self.fail_next > 0:
            self.fail_next -= 1
            raise self.fail_error
        text = self.compose(ctx)
        pieces = _PIECE.findall(text)
        for i, piece in enumerate(pieces):
            if self.fail_after_pieces is not None and i >= self.fail_after_pieces:
                self.fail_after_pieces = None
                raise ProviderError(
                    "provider_stream_interrupted", "Mock interruption", retryable=True
                )
            if self.delay_ms:
                await asyncio.sleep(self.delay_ms / 1000)
            else:
                await asyncio.sleep(0)
            yield TextDelta(piece)
        prompt_tokens = sum(approx_token_count(m["content"]) for m in build_messages(ctx))
        yield UsageReport(prompt_tokens, approx_token_count(text), estimated=True)
