import argparse
import json
import os
import random
import sys
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from statistics import mean

import yaml
from pydantic import Field
from qdrant_client import QdrantClient

from tarot.ingest.chunk import chunk, qwen_token_counter
from tarot.ingest.index import (
    BM25_SCHEME,
    EMBEDDING_MODEL,
    has_sparse_vector,
    qwen_embedder,
    reindex_needed,
)
from tarot.retrieval.evaluate import G2, load_split, score_questions
from tarot.retrieval.index_g1 import parsed_g1
from tarot.retrieval.search import SearchMode, qwen_reranker
from tarot.schemas import ChunkingVariant, TarotModel, sha256_hex
from tarot.schemas.eval_result import EvalResult, MetricResult

ROUNDS = 5000


def case_ids_hash(ids: Iterable[str]) -> str:
    return "sha256:" + sha256_hex("\n".join(sorted(ids)))


def filing_bootstrap(document_ids: list[str], diff: list[float]) -> tuple[float, float]:
    # shortcut: copy of experiments/e1/analyze.py (a script); share it if a third user appears
    by_doc = defaultdict(list)
    for doc, d in zip(document_ids, diff, strict=True):
        by_doc[doc].append(d)
    docs, rng = sorted(by_doc), random.Random(0)
    means = sorted(
        mean(d for doc in rng.choices(docs, k=len(docs)) for d in by_doc[doc])
        for _ in range(ROUNDS)
    )
    return means[int(0.025 * ROUNDS)], means[int(0.975 * ROUNDS) - 1]


class E1Config(TarotModel):
    variant: ChunkingVariant
    k: int = Field(ge=1)
    qdrant_path: str


class E2Config(TarotModel):
    variant: ChunkingVariant
    mode: SearchMode
    k: int = Field(ge=1)
    qdrant_path: str


def load_config(path: Path) -> E1Config:
    return E1Config.model_validate(yaml.safe_load(path.read_bytes()))


def load_e2_config(path: Path) -> E2Config:
    return E2Config.model_validate(yaml.safe_load(path.read_bytes()))


def require_current_index(
    qdrant: QdrantClient,
    rows: list[dict],
    variant: ChunkingVariant,
    *,
    require_sparse: bool = False,
) -> None:
    name, wanted = f"chunks_{variant}", {r["document_id"] for r in rows}
    if not qdrant.collection_exists(name):
        raise SystemExit(f"no {name} collection in the index; build it with index_g1")
    if require_sparse and not has_sparse_vector(qdrant, name):
        raise SystemExit(reindex_needed(name))
    expected, indexed, count = defaultdict(set), defaultdict(set), qwen_token_counter()
    for doc in parsed_g1():
        if (document_id := doc.document.document_id) in wanted:
            for c in chunk(doc, variant, count):
                body = f"{c.header}\n\n{c.text}" if c.header else c.text
                key = json.dumps([EMBEDDING_MODEL.name, EMBEDDING_MODEL.version, BM25_SCHEME, body])
                expected[document_id].add((str(c.chunk_id), sha256_hex(key)))
    points, offset = qdrant.scroll(name, limit=256, with_payload=True)
    while True:
        for point in points:
            payload = point.payload or {}
            indexed[payload["document_id"]].add((str(point.id), payload["embedding_fingerprint"]))
        if offset is None:
            break
        points, offset = qdrant.scroll(name, offset=offset, limit=256, with_payload=True)
    if stale := sorted(d for d in wanted if not expected[d] or indexed[d] != expected[d]):
        raise SystemExit(f"{name} does not match the current corpus for {', '.join(stale)}")


def run_e1(rows: list[dict], config: Path) -> dict[str, dict[str, float]]:
    c = load_config(config)
    qdrant = QdrantClient(path=c.qdrant_path)
    try:
        require_current_index(qdrant, rows, c.variant)
        _, per_question = score_questions(qdrant, qwen_embedder(), rows, c.variant, c.k)
    finally:
        qdrant.close()
    ids = [r["id"] for r in rows]
    return {name: dict(zip(ids, s, strict=True)) for name, s in per_question.items()}


def run_e2(rows: list[dict], config: Path) -> dict[str, dict[str, float]]:
    c = load_e2_config(config)
    qdrant = QdrantClient(path=c.qdrant_path)
    try:
        require_current_index(
            qdrant, rows, c.variant, require_sparse=c.mode is not SearchMode.DENSE
        )
        rerank = qwen_reranker() if c.mode is SearchMode.HYBRID_RERANK else None
        _, per_question = score_questions(
            qdrant, qwen_embedder(), rows, c.variant, c.k, mode=c.mode, rerank=rerank
        )
    finally:
        qdrant.close()
    ids = [r["id"] for r in rows]
    return {name: dict(zip(ids, s, strict=True)) for name, s in per_question.items()}


EXPERIMENTS = {"E1": run_e1, "E2": run_e2}


def compare(name: str, rows: list[dict], base: dict, new: dict) -> MetricResult:
    ids = sorted(base)
    filing = {r["id"]: r["document_id"] for r in rows}
    before, after = mean(base[i] for i in ids), mean(new[i] for i in ids)
    ci = filing_bootstrap([filing[i] for i in ids], [new[i] - base[i] for i in ids])
    return MetricResult(name=name, baseline=before, proposed=after, delta=after - before, ci_95=ci)


def check_rows(rows: list[dict], split: str, version: str, snapshot: str) -> None:
    if not rows:
        raise SystemExit(f"no cases in the {split} split")
    for r in rows:
        for field, wanted in (("dataset_version", version), ("corpus_snapshot", snapshot)):
            if r[field] != wanted:
                raise SystemExit(f"{r['id']} has {field} {r[field]!r}, not {wanted!r}")
    if len({r["id"] for r in rows}) != len(rows):
        raise SystemExit("case ids are not unique")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m eval.run")
    for name in ("--exp-id", "--dataset-version", "--corpus-snapshot"):
        p.add_argument(name, required=True)
    for name in ("--baseline", "--proposed", "--out"):
        p.add_argument(name, type=Path, required=True)
    p.add_argument("--split", choices=["dev", "test"], default="dev")
    a = p.parse_args(argv)
    if a.out.exists():
        raise SystemExit(f"{a.out} already exists; delete it or choose another --out")
    if (experiment := EXPERIMENTS.get(a.exp_id)) is None:
        raise SystemExit(f"unknown experiment {a.exp_id!r}")
    if a.split == "test":
        print("WARNING: reading the locked test split; use it for final runs only", file=sys.stderr)
    rows = load_split(G2, a.split)
    check_rows(rows, a.split, a.dataset_version, a.corpus_snapshot)
    base, new = experiment(rows, a.baseline), experiment(rows, a.proposed)
    if base.keys() != new.keys():
        raise SystemExit(f"the configs report different metrics: {list(base)} and {list(new)}")
    ids = next(iter(base.values()))
    if any(scores.keys() != ids.keys() for scores in (*base.values(), *new.values())):
        raise SystemExit("the configs scored different case ids")
    result = EvalResult(
        exp_id=a.exp_id,
        dataset_version=a.dataset_version,
        corpus_snapshot=a.corpus_snapshot,
        case_ids_hash=case_ids_hash(ids),
        n_cases=len(ids),
        metrics=tuple(compare(m, rows, base[m], new[m]) for m in base),
    )
    a.out.parent.mkdir(parents=True, exist_ok=True)
    partial = a.out.with_name(a.out.name + ".partial")
    try:
        partial.write_text(result.model_dump_json(indent=2) + "\n")
        os.replace(partial, a.out)
    finally:
        partial.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
