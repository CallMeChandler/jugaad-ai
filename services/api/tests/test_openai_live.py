"""Opt-in check against the REAL OpenAI Responses API (one short, capped answer).

Skipped unless all are set in the environment (never commit them):
  JUGAAD_RUN_PROVIDER_TESTS=1  JUGAAD_OPENAI_API_KEY=...  JUGAAD_OPENAI_FAST_MODEL=...
Run: uv run pytest -m provider tests/test_openai_live.py
Verifies auth, request shape (store=false, streaming) and that real usage is reported.
"""

from __future__ import annotations

import os

import pytest
from pydantic import SecretStr

from app.ai.context import AnswerContext
from app.contracts.common import AnswerLength, AnswerStyle, QuestionKind, SessionMode
from app.providers.base import TextDelta, UsageReport
from app.providers.openai_llm import OpenAILLM

pytestmark = [
    pytest.mark.provider,
    pytest.mark.skipif(
        not (
            os.environ.get("JUGAAD_RUN_PROVIDER_TESTS") == "1"
            and os.environ.get("JUGAAD_OPENAI_API_KEY")
            and os.environ.get("JUGAAD_OPENAI_FAST_MODEL")
        ),
        reason="real-provider test: set JUGAAD_RUN_PROVIDER_TESTS=1 plus OpenAI key/model",
    ),
]


async def test_real_openai_streams_text_and_usage() -> None:
    llm = OpenAILLM(
        SecretStr(os.environ["JUGAAD_OPENAI_API_KEY"]),
        os.environ["JUGAAD_OPENAI_FAST_MODEL"],
        base_url=os.environ.get("JUGAAD_OPENAI_BASE_URL", "https://api.openai.com/v1"),
        timeout_s=30,
    )
    ctx = AnswerContext(
        question="In one sentence, what is a hash map?",
        kind=QuestionKind.TECHNICAL,
        style=AnswerStyle.QUICK,
        mode=SessionMode.PRACTICE,
        role="Backend engineer",
        company=None,
        code_language="python",
        answer_length=AnswerLength.SHORT,
    )
    try:
        events = [e async for e in llm.stream(ctx)]
    finally:
        await llm.aclose()
    assert "".join(e.text for e in events if isinstance(e, TextDelta)).strip()
    usage = events[-1]
    assert isinstance(usage, UsageReport)
    assert not usage.estimated
    assert usage.output_tokens > 0
