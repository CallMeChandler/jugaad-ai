"""OpenAI embeddings adapter (real mode only).

Wire protocol (checked 2026-12-08 against the official openai-python SDK types,
generated from OpenAI's API spec): `POST {base}/embeddings` with `model`, `input`
(list of strings; at most 2048 inputs, 8192 tokens each, 300k tokens per request),
`encoding_format: "float"` and optional `dimensions` (text-embedding-3 and later).
Response: `data[{embedding, index}]`, `usage{prompt_tokens, total_tokens}`.

Inputs are batched well under the documented limits. The model ID and optional
dimensions come from configuration; nothing is guessed.
"""

from __future__ import annotations

from typing import Any

import httpx
from pydantic import SecretStr

from app.contracts.common import ProviderMode
from app.providers.base import EmbeddingBatch, ProviderError
from app.providers.openai_llm import map_http_error

MAX_INPUTS_PER_REQUEST = 256
MAX_CHARS_PER_INPUT = 8000  # chunks are ~600 tokens; this only guards pathological input


class OpenAIEmbeddings:
    name = "openai"
    mode = ProviderMode.REAL

    def __init__(
        self,
        api_key: SecretStr,
        model: str,
        dimensions: int | None = None,
        *,
        base_url: str = "https://api.openai.com/v1",
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not model:
            raise ValueError("OpenAI embedding model must be configured explicitly")
        self.model = model
        self.dimensions = dimensions
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={
                "Authorization": f"Bearer {api_key.get_secret_value()}",
                "Content-Type": "application/json",
                "User-Agent": "jugaad-api",
            },
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            transport=transport,
        )

    async def embed(self, texts: list[str]) -> EmbeddingBatch:
        vectors: list[list[float]] = []
        tokens = 0
        for start in range(0, len(texts), MAX_INPUTS_PER_REQUEST):
            batch = [
                t[:MAX_CHARS_PER_INPUT] or " "
                for t in texts[start : start + MAX_INPUTS_PER_REQUEST]
            ]
            body: dict[str, Any] = {"model": self.model, "input": batch, "encoding_format": "float"}
            if self.dimensions is not None:
                body["dimensions"] = self.dimensions
            try:
                resp = await self._client.post("embeddings", json=body)
            except httpx.TimeoutException:
                raise ProviderError(
                    "embedding_timeout", "OpenAI embeddings timed out.", retryable=True
                ) from None
            except httpx.TransportError as exc:
                raise ProviderError(
                    "embedding_unavailable",
                    f"Cannot reach OpenAI ({type(exc).__name__}).",
                    retryable=True,
                ) from None
            if resp.status_code != 200:
                raise map_http_error(resp, self.model, "embedding")
            vectors.extend(self._parse(resp, len(batch)))
            usage = resp.json().get("usage") or {}
            tokens += int(usage.get("prompt_tokens") or 0)
        return EmbeddingBatch(vectors, tokens)

    @staticmethod
    def _parse(resp: httpx.Response, expected: int) -> list[list[float]]:
        try:
            data = resp.json()["data"]
            ordered = sorted(data, key=lambda d: int(d["index"]))
            out = [[float(x) for x in d["embedding"]] for d in ordered]
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError(
                "embedding_bad_response", "OpenAI returned malformed embeddings.", retryable=True
            ) from exc
        if len(out) != expected or len({len(v) for v in out}) > 1:
            raise ProviderError(
                "embedding_bad_response", "OpenAI returned malformed embeddings.", retryable=True
            )
        return out

    async def aclose(self) -> None:
        await self._client.aclose()
