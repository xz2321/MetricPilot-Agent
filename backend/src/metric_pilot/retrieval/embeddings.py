"""Pluggable embedding providers (TEI, OpenAI-compatible, and deterministic local)."""

import hashlib
import math
from collections.abc import Sequence
from typing import Protocol
from urllib.parse import urlparse

import httpx

from metric_pilot.config.settings import Settings


def _build_httpx_client(base_url: str, timeout: float) -> httpx.AsyncClient:
    host = (urlparse(base_url).hostname or "").lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        return httpx.AsyncClient(timeout=timeout, trust_env=False)
    return httpx.AsyncClient(timeout=timeout)


class EmbeddingProvider(Protocol):
    """Unified async embedding provider interface."""

    dim: int

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of documents into fixed-size float vectors."""
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Embed a single query string."""
        ...

    async def aclose(self) -> None:
        """Close underlying network resources if any."""
        ...


def _chunked(items: Sequence[str], size: int) -> list[list[str]]:
    return [list(items[idx : idx + size]) for idx in range(0, len(items), size)]


class TEIEmbeddingProvider:
    """Client for HuggingFace Text Embeddings Inference (/embed)."""

    def __init__(
        self,
        base_url: str,
        *,
        dim: int = 1024,
        batch_size: int = 16,
        timeout: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.dim = dim
        self.batch_size = batch_size
        self._owns_client = client is None
        self._client = client or _build_httpx_client(self.base_url, timeout)

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        for batch in _chunked(texts, self.batch_size):
            response = await self._client.post(
                f"{self.base_url}/embed",
                json={"inputs": batch, "truncate": True},
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list) or len(payload) != len(batch):
                raise ValueError("Unexpected TEI /embed response payload")
            vectors.extend([[float(v) for v in vec] for vec in payload])
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self.embed_documents([text])
        return vectors[0]

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


class OpenAICompatibleEmbeddingProvider:
    """Client for OpenAI-compatible /embeddings endpoints."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str = "",
        dim: int = 1024,
        batch_size: int = 10,
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.dim = dim
        self.batch_size = batch_size
        self._owns_client = client is None
        self._client = client or _build_httpx_client(self.base_url, timeout)

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        vectors: list[list[float]] = []
        for batch in _chunked(texts, self.batch_size):
            response = await self._client.post(
                f"{self.base_url}/embeddings",
                headers=headers,
                json={"model": self.model, "input": batch, "dimensions": self.dim},
            )
            response.raise_for_status()
            data = response.json().get("data", [])
            ordered = sorted(data, key=lambda item: item["index"])
            if len(ordered) != len(batch):
                raise ValueError("Unexpected /embeddings response item count")
            vectors.extend([[float(v) for v in item["embedding"]] for item in ordered])
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self.embed_documents([text])
        return vectors[0]

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


class DeterministicEmbeddingProvider:
    """Fast local character n-gram hash embedding provider for tests and offline seeding."""

    def __init__(self, dim: int = 1024) -> None:
        if dim <= 0:
            raise ValueError("dim must be positive")
        self.dim = dim

    def _embed_one(self, text: str) -> list[float]:
        cleaned = "".join(text.lower().split())
        if not cleaned:
            vec = [0.0] * self.dim
            vec[0] = 1.0
            return vec

        tokens: list[str] = list(cleaned)
        for n in (2, 3):
            if len(cleaned) >= n:
                tokens.extend(cleaned[i : i + n] for i in range(len(cleaned) - n + 1))

        vec = [0.0] * self.dim
        for token in tokens:
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            raw = int.from_bytes(digest, "little")
            idx = raw % self.dim
            sign = 1.0 if ((raw >> 63) & 1) == 0 else -1.0
            weight = 1.0 + (0.5 if len(token) > 1 else 0.0)
            vec[idx] += sign * weight

        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._embed_one(text)

    async def aclose(self) -> None:
        return None


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Instantiate the configured EmbeddingProvider."""
    if settings.embedding_provider == "deterministic":
        return DeterministicEmbeddingProvider(dim=settings.embedding_dim)
    if settings.embedding_provider == "openai_compatible":
        return OpenAICompatibleEmbeddingProvider(
            base_url=settings.embedding_base_url,
            model=settings.embedding_model,
            api_key=settings.embedding_api_key,
            dim=settings.embedding_dim,
        )
    return TEIEmbeddingProvider(
        base_url=settings.embedding_base_url,
        dim=settings.embedding_dim,
    )
