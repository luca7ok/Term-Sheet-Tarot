from math import log2

from tarot.schemas import Span


def relevant(chunk: Span, gold: list[Span]) -> bool:
    return any(chunk.start < g.end and g.start < chunk.end for g in gold)


def recall_at_k(gold: list[Span], ranked: list[Span], k: int) -> float:
    return sum(any(relevant(r, [g]) for r in ranked[:k]) for g in gold) / len(gold)


def ndcg_at_k(gold: list[Span], ranked: list[Span], doc_chunks: list[Span], k: int) -> float:
    dcg = sum(1 / log2(i + 2) for i, r in enumerate(ranked[:k]) if relevant(r, gold))
    ideal = min(k, sum(relevant(c, gold) for c in doc_chunks))
    return dcg / sum(1 / log2(i + 2) for i in range(ideal))
