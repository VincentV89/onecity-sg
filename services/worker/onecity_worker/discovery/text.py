"""Deterministic tokenization, chunking and BM25 shared by the ingest index builder and the baseline adapter.

Token counting uses the same rule for both discovery paths so the 6000-token evidence budget is symmetric.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

TOKEN_RE = re.compile(r"\w+|[^\w\s]")
WORD_RE = re.compile(r"[a-z0-9_]+")
INDEX_VERSION = "bm25-v1(k1=1.2,b=0.75,chunk=600,overlap=80)"
CHUNK_TOKENS = 600
OVERLAP_TOKENS = 80
STOPWORDS = frozenset(
    "a an and are as at be by for from how in into is it of on or the to was were what which with".split()
)


def count_tokens(text: str) -> int:
    return len(TOKEN_RE.findall(text))


def terms(text: str) -> list[str]:
    return [t for t in WORD_RE.findall(text.lower()) if t not in STOPWORDS]


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    uri: str
    text: str
    tokens: int


def chunk_document(
    doc_id: str, title: str, uri: str, text: str, size: int = CHUNK_TOKENS, overlap: int = OVERLAP_TOKENS
) -> list[Chunk]:
    """Split into overlapping windows of `size` tokens; windows are aligned on whitespace boundaries."""
    words = text.split()
    chunks, start, n = [], 0, 0
    # Map words to cumulative token counts so the window respects the token budget.
    word_tokens = [count_tokens(w) for w in words]
    while start < len(words):
        total, end = 0, start
        while end < len(words) and total + word_tokens[end] <= size:
            total += word_tokens[end]
            end += 1
        end = max(end, start + 1)
        body = " ".join(words[start:end])
        chunks.append(Chunk(f"{doc_id}#c{n:03d}", doc_id, title, uri, body, count_tokens(body)))
        n += 1
        if end >= len(words):
            break
        back, back_tokens = end, 0
        while back > start + 1 and back_tokens < overlap:
            back -= 1
            back_tokens += word_tokens[back]
        start = back
    return chunks


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = docs
        self.n = len(docs)
        self.avgdl = sum(len(d) for d in docs) / self.n if self.n else 0.0
        self.tf = [Counter(d) for d in docs]
        df: Counter[str] = Counter()
        for d in docs:
            df.update(set(d))
        self.idf = {t: math.log(1 + (self.n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for i, tf in enumerate(self.tf):
            dl = len(self.docs[i])
            s = 0.0
            for t in query:
                if t not in tf:
                    continue
                f = tf[t]
                s += (
                    self.idf[t]
                    * f
                    * (self.k1 + 1)
                    / (f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1)))
                )
            out.append(s)
        return out

    def rank(self, query: list[str], top_k: int) -> list[tuple[int, float]]:
        scored = [(i, s) for i, s in enumerate(self.scores(query)) if s > 0]
        # Stable, deterministic ordering: score desc then index asc.
        scored.sort(key=lambda x: (-round(x[1], 12), x[0]))
        return scored[:top_k]
