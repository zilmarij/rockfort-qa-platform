"""Embedding providers behind one small interface.

- GeminiEmbedder: real semantic embeddings (gemini-embedding-001), asymmetric task types
  (RETRIEVAL_DOCUMENT for chunks, RETRIEVAL_QUERY for questions), batched, retried.
- LocalHashEmbedder: deterministic feature-hashing vectors. Lexical, not semantic. Used by the
  automated tests and as an offline fallback so the app runs without an API key.
"""
import hashlib
import math
import re
from functools import lru_cache
from typing import Protocol

from app.ai.retry import RETRYABLE_STATUS, AIProviderError, is_daily_quota, with_retries
from app.core.config import get_settings


class Embedder(Protocol):
    name: str
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...

    def embed_queries(self, texts: list[str]) -> list[list[float]]: ...


def _l2(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class GeminiEmbedder:
    BATCH = 100

    def __init__(self, api_key: str, model: str, dim: int, timeout_s: float, max_retries: int):
        from google import genai
        from google.genai import types

        self._types = types
        self._client = genai.Client(api_key=api_key,
                                    http_options=types.HttpOptions(timeout=int(timeout_s * 1000)))
        self.model = model
        self.dim = dim
        self.name = f"gemini-{dim}"
        self.max_retries = max_retries

    def _embed(self, texts: list[str], task: str) -> list[list[float]]:
        from google.genai import errors

        def call():
            try:
                resp = self._client.models.embed_content(
                    model=self.model, contents=texts,
                    config=self._types.EmbedContentConfig(task_type=task, output_dimensionality=self.dim),
                )
            except errors.APIError as e:
                if is_daily_quota(e.code, str(e.message)):
                    raise AIProviderError(f"Gemini embedding daily quota exhausted: {e.message}", retryable=False,
                                          status=e.code, kind="quota_exhausted") from e
                raise AIProviderError(f"Gemini embedding error {e.code}: {e.message}",
                                      retryable=e.code in RETRYABLE_STATUS, status=e.code) from e
            except Exception as e:  # network errors, timeouts
                raise AIProviderError(f"Gemini embedding request failed: {e}", retryable=True) from e
            # Truncated (MRL) vectors are not unit length; normalize so cosine scores are comparable.
            return [_l2(list(emb.values)) for emb in resp.embeddings]

        return with_retries(call, max_retries=self.max_retries)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.BATCH):
            out.extend(self._embed(texts[i:i + self.BATCH], "RETRIEVAL_DOCUMENT"))
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "RETRIEVAL_QUERY")[0]

    def embed_queries(self, texts: list[str]) -> list[list[float]]:
        """Many queries in one request (an evaluation sends all its exchange queries together)."""
        out: list[list[float]] = []
        for i in range(0, len(texts), self.BATCH):
            out.extend(self._embed(texts[i:i + self.BATCH], "RETRIEVAL_QUERY"))
        return out


_WORD = re.compile(r"[a-z0-9]+")


class LocalHashEmbedder:
    """Signed feature hashing of word unigrams + bigrams. Deterministic, no network."""

    def __init__(self, dim: int = 384):
        self.dim = dim
        self.name = f"local-{dim}"

    def _vec(self, text: str) -> list[float]:
        words = _WORD.findall(text.lower())
        feats = words + [f"{a}_{b}" for a, b in zip(words, words[1:])]
        v = [0.0] * self.dim
        for f in feats:
            h = int.from_bytes(hashlib.md5(f.encode()).digest()[:8], "big")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        return _l2(v)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)

    def embed_queries(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    if s.embedding_provider == "gemini":
        if not s.gemini_api_key:
            raise RuntimeError("EMBEDDING_PROVIDER=gemini but GEMINI_API_KEY is not set "
                               "(set the key, or EMBEDDING_PROVIDER=local for offline mode)")
        return GeminiEmbedder(s.gemini_api_key, s.embedding_model, s.embedding_dim,
                              s.ai_request_timeout_s, s.ai_max_retries)
    if s.embedding_provider == "local":
        return LocalHashEmbedder()
    raise RuntimeError(f"unknown EMBEDDING_PROVIDER '{s.embedding_provider}'")
