import random
from collections import defaultdict
from math import comb
from statistics import mean

from qdrant_client import QdrantClient

from tarot.ingest.index import qwen_embedder
from tarot.retrieval.evaluate import G2, chunk_spans, load_split, ndcg_at_k, recall_at_k, relevant
from tarot.retrieval.search import search
from tarot.schemas import ChunkingVariant, Span

VARIANTS = (ChunkingVariant.C0, ChunkingVariant.C1, ChunkingVariant.C2)
K, ROUNDS = 10, 5000


def random_recall(gold: list[Span], chunks: list[Span]) -> float:
    n = len(chunks)
    return mean(1 - comb(n - sum(relevant(c, [g]) for c in chunks), K) / comb(n, K) for g in gold)


def scores(qdrant: QdrantClient, embed, rows: list[dict], variant: ChunkingVariant) -> list[dict]:
    chunks = {d: chunk_spans(qdrant, variant, d) for d in {r["document_id"] for r in rows}}
    out = []
    for r in rows:
        gold = [Span(start=s["start"], end=s["end"]) for s in r["supporting_spans"]]
        hits = search(qdrant, embed, variant, r["document_id"], r["question"], K)
        ranked = [Span(start=h.span_start, end=h.span_end) for h in hits]
        doc = chunks[r["document_id"]]
        out.append(
            {
                "recall": recall_at_k(gold, ranked, K),
                "ndcg": ndcg_at_k(gold, ranked, doc, K),
                "random": random_recall(gold, doc),
            }
        )
    return out


def filing_bootstrap(rows: list[dict], diff: list[float]) -> tuple[float, float]:
    by_doc = defaultdict(list)
    for r, d in zip(rows, diff, strict=True):
        by_doc[r["document_id"]].append(d)
    docs, rng = sorted(by_doc), random.Random(0)
    means = sorted(
        mean(d for doc in rng.choices(docs, k=len(docs)) for d in by_doc[doc])
        for _ in range(ROUNDS)
    )
    return means[int(0.025 * ROUNDS)], means[int(0.975 * ROUNDS) - 1]


def main() -> None:
    rows = load_split(G2, "dev")
    qdrant, embed = QdrantClient(path="data/interim/e1/qdrant"), qwen_embedder()
    per = {v: scores(qdrant, embed, rows, v) for v in VARIANTS}
    for v, s in per.items():
        line = [f"{v} random recall@{K} {mean(x['random'] for x in s):.3f}"]
        for t in ("factoid", "benchmark"):
            sub = [x for r, x in zip(rows, s, strict=True) if r["question_type"] == t]
            line.append(
                f"{t} ({len(sub)}) recall {mean(x['recall'] for x in sub):.3f}"
                f" ndcg {mean(x['ndcg'] for x in sub):.3f}"
            )
        print(" | ".join(line))
    for a, b in (
        (VARIANTS[2], VARIANTS[0]),
        (VARIANTS[2], VARIANTS[1]),
        (VARIANTS[0], VARIANTS[1]),
    ):
        for m in ("recall", "ndcg"):
            diff = [x[m] - y[m] for x, y in zip(per[a], per[b], strict=True)]
            lo, hi = filing_bootstrap(rows, diff)
            print(f"{a} - {b} {m}: {mean(diff):+.3f}, 95% CI [{lo:+.3f}, {hi:+.3f}]")


if __name__ == "__main__":
    main()
