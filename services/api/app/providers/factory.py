"""Provider selection. Mock mode never touches the network.

Real mode only uses providers explicitly configured in settings; there is no
silent fallback to a different provider.
"""

from __future__ import annotations

from app.config import Settings
from app.providers.base import EmbeddingProvider, LLMProvider, SttProvider
from app.providers.fake_llm import FakeLLM
from app.providers.fake_stt import FakeStt


def build_stt(settings: Settings) -> SttProvider:
    """STT provider for the configured mode. Real mode = Deepgram (M3)."""
    if settings.provider_mode == "mock":
        return FakeStt()
    from app.providers.deepgram_stt import DeepgramStt

    # Config guardrails already require both in real mode; re-check defensively.
    if settings.deepgram_api_key is None or not settings.deepgram_model:
        raise ValueError("Real mode requires JUGAAD_DEEPGRAM_API_KEY and JUGAAD_DEEPGRAM_MODEL")
    return DeepgramStt(settings.deepgram_api_key, settings.deepgram_model)


def build_llm(settings: Settings) -> LLMProvider:
    """LLM provider for the configured mode. Real mode = OpenAI Responses API (M4)."""
    if settings.provider_mode == "mock":
        return FakeLLM(delay_ms=settings.mock_stream_delay_ms)
    from app.providers.openai_llm import OpenAILLM

    if settings.openai_api_key is None or not settings.openai_fast_model:
        raise ValueError("Real mode requires JUGAAD_OPENAI_API_KEY and JUGAAD_OPENAI_FAST_MODEL")
    return OpenAILLM(
        settings.openai_api_key,
        settings.openai_fast_model,
        settings.openai_strong_model,
        base_url=settings.openai_base_url,
        timeout_s=settings.provider_timeout_s,
        vision_model=settings.openai_vision_model,
        image_detail=settings.openai_image_detail,
        reasoning_effort=settings.openai_reasoning_effort,
    )


def build_embeddings(settings: Settings) -> EmbeddingProvider | None:
    """Real embeddings only when an embedding model is configured; otherwise retrieval
    is keyword-only (mock mode never pretends to have semantic search)."""
    if settings.provider_mode == "mock" or not settings.openai_embedding_model:
        return None
    from app.providers.openai_embeddings import OpenAIEmbeddings

    if settings.openai_api_key is None:
        raise ValueError("Real embeddings require JUGAAD_OPENAI_API_KEY")
    return OpenAIEmbeddings(
        settings.openai_api_key,
        settings.openai_embedding_model,
        settings.openai_embedding_dimensions,
        base_url=settings.openai_base_url,
        timeout_s=settings.provider_timeout_s,
    )


def build_fallback_llm(settings: Settings) -> LLMProvider | None:
    """Operator-approved fallback (real mode only). Used only for users who opt in."""
    if settings.provider_mode == "mock" or settings.llm_fallback == "none":
        return None
    from app.providers.anthropic_llm import AnthropicLLM

    if settings.anthropic_api_key is None or not settings.anthropic_fast_model:
        raise ValueError("Anthropic fallback requires JUGAAD_ANTHROPIC_API_KEY and _FAST_MODEL")
    return AnthropicLLM(
        settings.anthropic_api_key,
        settings.anthropic_fast_model,
        settings.anthropic_strong_model,
        vision_model=settings.anthropic_vision_model,
        effort=settings.anthropic_effort,
        base_url=settings.anthropic_base_url,
        timeout_s=settings.provider_timeout_s,
    )


def build_providers(
    settings: Settings,
) -> tuple[LLMProvider, SttProvider, EmbeddingProvider | None]:
    return build_llm(settings), build_stt(settings), build_embeddings(settings)
