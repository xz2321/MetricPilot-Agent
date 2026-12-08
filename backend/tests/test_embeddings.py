"""Tests for deterministic, TEI, and OpenAI-compatible embedding providers."""

import json
import math

import httpx

from metric_pilot.retrieval.embeddings import (
    DeterministicEmbeddingProvider,
    OpenAICompatibleEmbeddingProvider,
    TEIEmbeddingProvider,
)


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


async def test_deterministic_embedding_provider():
    provider = DeterministicEmbeddingProvider(dim=256)
    vecs = await provider.embed_documents(["成交总额 GMV", "销售额", "系统数据库连接超时"])
    assert len(vecs) == 3
    for vec in vecs:
        assert len(vec) == 256
        norm = math.sqrt(sum(v * v for v in vec))
        assert math.isclose(norm, 1.0, rel_tol=1e-5)

    sim_related = _cosine(await provider.embed_query("销售总额"), vecs[1])
    sim_unrelated = _cosine(await provider.embed_query("销售总额"), vecs[2])
    assert sim_related > sim_unrelated


async def test_tei_embedding_provider_batching():
    seen_batches: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/embed"
        body = json.loads(request.content.decode("utf-8"))
        inputs = body["inputs"]
        seen_batches.append(inputs)
        return httpx.Response(200, json=[[float(i), 1.0] for i, _ in enumerate(inputs)])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = TEIEmbeddingProvider(
            "http://tei.local", dim=2, batch_size=2, client=client
        )
        vecs = await provider.embed_documents(["a", "b", "c"])

    assert seen_batches == [["a", "b"], ["c"]]
    assert vecs == [[0.0, 1.0], [1.0, 1.0], [0.0, 1.0]]


async def test_openai_compatible_embedding_provider_ordering():
    seen_batches: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/embeddings"
        assert request.headers["Authorization"] == "Bearer test-token"
        body = json.loads(request.content.decode("utf-8"))
        assert body["dimensions"] == 2
        inputs = body["input"]
        seen_batches.append(inputs)
        if len(inputs) == 2:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"index": 1, "embedding": [0.2, 0.8]},
                        {"index": 0, "embedding": [0.9, 0.1]},
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": [0.5, 0.5]}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatibleEmbeddingProvider(
            "https://api.example.com/v1",
            "bge-m3",
            api_key="test-token",
            dim=2,
            batch_size=2,
            client=client,
        )
        vecs = await provider.embed_documents(["first", "second", "third"])

    assert seen_batches == [["first", "second"], ["third"]]
    assert vecs == [[0.9, 0.1], [0.2, 0.8], [0.5, 0.5]]
