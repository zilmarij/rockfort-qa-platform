"""Keyword (sparse) vectors for hybrid search.

Tokens are hashed to stable indices with a log-scaled term frequency.
Qdrant applies IDF server-side (Modifier.IDF), giving BM25-style keyword
matching. This catches exact terms that dense embeddings blur:
order numbers, "30 days", product names, policy codes.
"""
import math
import re
import zlib

_TOKEN = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*")
STOPWORDS = frozenset(
    "a an and are as at be but by can do for from has have how i if in is it its me my no not of on or our "
    "so that the their them then there these they this to us was we what when where which who will with you "
    "your".split()
)


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in STOPWORDS and len(t) > 1]


def sparse_vector(text: str) -> tuple[list[int], list[float]]:
    counts: dict[int, int] = {}
    for tok in tokenize(text):
        idx = zlib.crc32(tok.encode())  # stable across processes (unlike hash())
        counts[idx] = counts.get(idx, 0) + 1
    indices = sorted(counts)
    return indices, [1.0 + math.log(counts[i]) for i in indices]
