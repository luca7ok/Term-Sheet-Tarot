import argparse
import json
from math import log2
from pathlib import Path
from statistics import mean

from qdrant_client import QdrantClient, models

from tarot.ingest.index import EMBEDDING_MODEL, Embedder, qwen_embedder
from tarot.retrieval.search import DEFAULT_MODE, Reranker, SearchMode, search
from tarot.schemas import ChunkingVariant, Span

G2 = Path("data/golden/g2_qa")


def relevant(chunk: Span, gold: list[Span]) -> bool:
    return any(chunk.start < g.end and g.start < chunk.end for g in gold)


def recall_at_k(gold: list[Span], ranked: list[Span], k: int) -> float:
    return sum(any(relevant(r, [g]) for r in ranked[:k]) for g in gold) / len(gold)


def ndcg_at_k(gold: list[Span], ranked: list[Span], doc_chunks: list[Span], k: int) -> float:
    dcg = sum(1 / log2(i + 2) for i, r in enumerate(ranked[:k]) if relevant(r, gold))
    ideal = min(k, sum(relevant(c, gold) for c in doc_chunks))
    return dcg / sum(1 / log2(i + 2) for i in range(ideal))


def load_split(g2: Path, split: str) -> list[dict]:
    test = set((g2 / "test_documents.txt").read_text().split())
    rows = [json.loads(line) for line in (g2 / "generated.jsonl").read_text().splitlines()]
    return [r for r in rows if (r["document_id"] in test) == (split == "test")]


def chunk_spans(qdrant: QdrantClient, variant: ChunkingVariant, document_id: str) -> list[Span]:
    scope = models.Filter(
        must=models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id))
    )
    spans, offset = [], None
    while True:
        points, offset = qdrant.scroll(
            f"chunks_{variant}", scope, offset=offset, limit=256, with_payload=True
        )
        payloads = [p.payload or {} for p in points]
        spans += [Span(start=p["span_start"], end=p["span_end"]) for p in payloads]
        if offset is None:
            return spans


def score_questions(
    qdrant: QdrantClient,
    embed: Embedder,
    rows: list[dict],
    variant: ChunkingVariant,
    k: int,
    *,
    mode: SearchMode | str = DEFAULT_MODE,
    rerank: Reranker | None = None,
) -> tuple[dict[str, float], dict[str, list[float]]]:
    """Return the mean report and, under the same metric names, one score per row in row order."""
    chunks = {d: chunk_spans(qdrant, variant, d) for d in sorted({r["document_id"] for r in rows})}
    if missing := [d for d, spans in chunks.items() if not spans]:
        raise ValueError(f"chunks_{variant} has no chunks for {missing}")
    recall, ndcg, n_relevant = [], [], []
    for r in rows:
        gold = [Span(start=s["start"], end=s["end"]) for s in r["supporting_spans"]]
        hits = search(
            qdrant, embed, variant, r["document_id"], r["question"], k, mode=mode, rerank=rerank
        )
        ranked = [Span(start=h.span_start, end=h.span_end) for h in hits]
        recall.append(recall_at_k(gold, ranked, k))
        ndcg.append(ndcg_at_k(gold, ranked, chunks[r["document_id"]], k))
        n_relevant.append(sum(relevant(c, gold) for c in chunks[r["document_id"]]))
    summary = {
        "questions": len(rows),
        f"recall@{k}": mean(recall),
        f"ndcg@{k}": mean(ndcg),
        "chunks_per_document": mean(len(spans) for spans in chunks.values()),
        "relevant_chunks_per_question": mean(n_relevant),
    }
    return summary, {f"recall@{k}": recall, f"ndcg@{k}": ndcg}


def evaluate(
    qdrant: QdrantClient,
    embed: Embedder,
    rows: list[dict],
    variant: ChunkingVariant,
    k: int,
    *,
    mode: SearchMode | str = DEFAULT_MODE,
    rerank: Reranker | None = None,
) -> dict[str, float]:
    return score_questions(qdrant, embed, rows, variant, k, mode=mode, rerank=rerank)[0]


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m tarot.retrieval.evaluate")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--variants", nargs="+", default=["c0", "c1", "c2"])
    p.add_argument("--split", choices=["dev", "test"], default="dev")
    p.add_argument("--k", type=int, default=10)
    p.add_argument("--g2", type=Path, default=G2)
    where = p.add_mutually_exclusive_group()
    where.add_argument("--qdrant-url", default="http://localhost:6333")
    where.add_argument("--qdrant-path")
    a = p.parse_args(argv)
    rows = load_split(a.g2, a.split)
    qdrant = QdrantClient(path=a.qdrant_path) if a.qdrant_path else QdrantClient(a.qdrant_url)
    embed = qwen_embedder()
    report = {
        "dataset_version": rows[0]["dataset_version"],
        "corpus_snapshot": rows[0]["corpus_snapshot"],
        "split": a.split,
        "k": a.k,
        "embedding_model": EMBEDDING_MODEL.model_dump(),
        "results": {v: evaluate(qdrant, embed, rows, ChunkingVariant(v), a.k) for v in a.variants},
    }
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["results"], indent=2))


if __name__ == "__main__":
    main()
