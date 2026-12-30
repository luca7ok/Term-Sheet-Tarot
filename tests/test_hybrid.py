import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pytest
from qdrant_client import QdrantClient, models

from eval import run
from tarot.ingest.chunk import chunk
from tarot.ingest.index import (
    SPARSE_VECTOR_NAME,
    bm25_document_vector,
    bm25_query_vector,
    index_chunks,
)
from tarot.ingest.parse import parse_file
from tarot.retrieval.search import DEFAULT_MODE, RRF_LIMIT, SearchMode, search
from tarot.schemas import Chunk, ChunkingVariant, DocumentSource, Span, sha256_hex

DOC_TEXT = (
    "ARTICLE IV\n"
    "Section 4.1 Liquidation. Holders receive the original purchase price upon exit.\n\n"
    "Section 4.2 Voting. Each holder of preferred stock casts one vote per share.\n\n"
    "Section 4.3 Conversion. Automatic conversion occurs upon a Qualified IPO with gross "
    "proceeds of at least fifty million dollars.\n"
)


def _chunk_text(tmp_path: Path, doc_id: str, text: str, variant: ChunkingVariant) -> list[Chunk]:
    path = tmp_path / f"{doc_id}.txt"
    path.write_text(text)
    parsed = parse_file(path, doc_id, DocumentSource.UPLOAD)
    return chunk(parsed, variant, lambda s: len(s.split()))


def _simple_embed(texts: list[str]) -> list[list[float]]:
    return [[1.0, 0.0] if "vot" in t.lower() else [0.0, 1.0] for t in texts]


def test_default_mode_is_dense_and_matches_explicit_dense(tmp_path: Path):
    assert DEFAULT_MODE is SearchMode.DENSE
    chunks = _chunk_text(tmp_path, "d", DOC_TEXT, ChunkingVariant.C1)
    qdrant = QdrantClient(":memory:")
    index_chunks(qdrant, chunks, _simple_embed, {})

    default_hits = search(qdrant, _simple_embed, ChunkingVariant.C1, "d", "How do shares vote?", 3)
    dense_hits = search(
        qdrant, _simple_embed, ChunkingVariant.C1, "d", "How do shares vote?", 3, mode="dense"
    )
    assert default_hits == dense_hits
    assert len(default_hits) == 3
    assert "one vote" in default_hits[0].text


def test_exact_defined_term_ranks_first_in_hybrid_when_dense_misses(tmp_path: Path):
    chunks = _chunk_text(tmp_path, "d", DOC_TEXT, ChunkingVariant.C2)
    qdrant = QdrantClient(":memory:")

    # Dense embedder deliberately prefers the Voting section for all queries, simulating
    # semantic dilution where dense retrieval misses an exact defined term ("Qualified IPO").
    def biased_dense(texts: list[str]) -> list[list[float]]:
        vectors = []
        for t in texts:
            if t.startswith("Instruct:"):
                vectors.append([1.0, 0.0])
            elif "Voting" in t:
                vectors.append([0.99, 0.14])
            elif "Qualified IPO" in t:
                vectors.append([0.70, 0.71])
            else:
                vectors.append([0.85, 0.52])
        return vectors

    index_chunks(qdrant, chunks, biased_dense, {})

    dense_hits = search(
        qdrant, biased_dense, ChunkingVariant.C2, "d", "Qualified IPO", 3, mode="dense"
    )
    assert "Qualified IPO" not in dense_hits[0].text

    hybrid_hits = search(
        qdrant, biased_dense, ChunkingVariant.C2, "d", "Qualified IPO", 3, mode="hybrid"
    )
    assert "Qualified IPO" in hybrid_hits[0].text


def test_hybrid_and_rerank_never_return_chunks_from_another_document(tmp_path: Path):
    doc_a = _chunk_text(tmp_path, "doc_a", DOC_TEXT, ChunkingVariant.C2)
    other_text = (
        "ARTICLE I\n"
        "Section 1.1 Qualified IPO. Qualified IPO Qualified IPO Qualified IPO definition.\n"
    )
    doc_b = _chunk_text(tmp_path, "doc_b", other_text, ChunkingVariant.C2)
    qdrant = QdrantClient(":memory:")
    index_chunks(qdrant, doc_a + doc_b, _simple_embed, {})

    doc_a_ids = {str(c.chunk_id) for c in doc_a}
    hybrid_hits = search(
        qdrant, _simple_embed, ChunkingVariant.C2, "doc_a", "Qualified IPO", 10, mode="hybrid"
    )
    assert hybrid_hits
    assert {h.chunk_id for h in hybrid_hits} <= doc_a_ids

    rerank_hits = search(
        qdrant,
        _simple_embed,
        ChunkingVariant.C2,
        "doc_a",
        "Qualified IPO",
        10,
        mode="hybrid_rerank",
        rerank=lambda _q, docs: [float(i) for i in range(len(docs))],
    )
    assert rerank_hits
    assert {h.chunk_id for h in rerank_hits} <= doc_a_ids


def _create_legacy_dense_only_collection(qdrant: QdrantClient, variant: ChunkingVariant) -> None:
    name = f"chunks_{variant}"
    qdrant.create_collection(
        name,
        vectors_config={"dense": models.VectorParams(size=2, distance=models.Distance.COSINE)},
    )
    qdrant.upsert(
        name,
        [
            models.PointStruct(
                id="11111111-1111-1111-1111-111111111111",
                vector={"dense": [1.0, 0.0]},
                payload={
                    "document_id": "d",
                    "variant": str(variant),
                    "section_path": ["Section 1.1"],
                    "span_start": 0,
                    "span_end": 10,
                    "content_hash": sha256_hex("legacy"),
                    "text": "Legacy text",
                    "header": None,
                    "embedding_fingerprint": sha256_hex("legacy-fp"),
                },
            )
        ],
        wait=True,
    )


def test_collection_without_sparse_vectors_raises_reindex_needed(tmp_path: Path):
    qdrant = QdrantClient(":memory:")
    _create_legacy_dense_only_collection(qdrant, ChunkingVariant.C2)

    # Dense mode still works on legacy collections.
    dense_hits = search(qdrant, _simple_embed, ChunkingVariant.C2, "d", "legacy", 5, mode="dense")
    assert len(dense_hits) == 1

    with pytest.raises(ValueError, match="re-index needed"):
        search(qdrant, _simple_embed, ChunkingVariant.C2, "d", "legacy", 5, mode="hybrid")

    with pytest.raises(ValueError, match="re-index needed"):
        search(
            qdrant,
            _simple_embed,
            ChunkingVariant.C2,
            "d",
            "legacy",
            5,
            mode="hybrid_rerank",
            rerank=lambda _q, docs: [1.0] * len(docs),
        )

    chunks = _chunk_text(tmp_path, "d", DOC_TEXT, ChunkingVariant.C2)
    with pytest.raises(ValueError, match="re-index needed"):
        index_chunks(qdrant, chunks, _simple_embed, {})


def test_fewer_than_50_candidates_and_k_larger_than_chunks(tmp_path: Path):
    chunks = _chunk_text(tmp_path, "d", DOC_TEXT, ChunkingVariant.C1)
    assert len(chunks) < RRF_LIMIT
    qdrant = QdrantClient(":memory:")
    index_chunks(qdrant, chunks, _simple_embed, {})

    hybrid_hits = search(
        qdrant, _simple_embed, ChunkingVariant.C1, "d", "Qualified IPO", 20, mode="hybrid"
    )
    assert len(hybrid_hits) == len(chunks)

    seen_counts: list[int] = []

    def fake_rerank(_query: str, docs: list[str]) -> list[float]:
        seen_counts.append(len(docs))
        return [1.0 if "Qualified IPO" in d else 0.1 for d in docs]

    rerank_hits = search(
        qdrant,
        _simple_embed,
        ChunkingVariant.C1,
        "d",
        "Qualified IPO",
        20,
        mode="hybrid_rerank",
        rerank=fake_rerank,
    )
    assert seen_counts == [len(chunks)]
    assert len(rerank_hits) == len(chunks)
    assert "Qualified IPO" in rerank_hits[0].text
    assert rerank_hits[0].score == 1.0


def test_rrf_caps_reranker_pool_at_50_and_reranks_to_k():
    n_chunks = 60
    chunks = []
    for i in range(n_chunks):
        text = f"Clause {i} discusses general corporate governance."
        chunks.append(
            Chunk(
                chunk_id=uuid5(NAMESPACE_URL, f"big:{i}"),
                document_id="big",
                variant=ChunkingVariant.C2,
                section_path=[f"Section {i}"],
                span=Span(start=i * 100, end=i * 100 + len(text)),
                text=text,
                header=f"Charter — Section {i}",
                content_hash=sha256_hex(text),
            )
        )
    qdrant = QdrantClient(":memory:")
    index_chunks(qdrant, chunks, lambda texts: [[1.0, 0.0] for _ in texts], {})

    info = qdrant.get_collection("chunks_c2")
    assert info.config.params.sparse_vectors is not None
    assert SPARSE_VECTOR_NAME in info.config.params.sparse_vectors

    reranked_sizes: list[int] = []

    def score_reverse(_query: str, docs: list[str]) -> list[float]:
        reranked_sizes.append(len(docs))
        return [float(idx) for idx in range(len(docs))]

    hits = search(
        qdrant,
        lambda texts: [[1.0, 0.0] for _ in texts],
        ChunkingVariant.C2,
        "big",
        "governance",
        5,
        mode="hybrid_rerank",
        rerank=score_reverse,
    )
    assert reranked_sizes == [RRF_LIMIT]
    assert len(hits) == 5
    assert [h.score for h in hits] == [49.0, 48.0, 47.0, 46.0, 45.0]

    # k larger than RRF_LIMIT and total chunks still returns all 60 chunks cleanly.
    all_hits = search(
        qdrant,
        lambda texts: [[1.0, 0.0] for _ in texts],
        ChunkingVariant.C2,
        "big",
        "governance",
        100,
        mode="hybrid",
    )
    assert len(all_hits) == n_chunks


def test_empty_result_and_empty_query_tokens(tmp_path: Path):
    chunks = _chunk_text(tmp_path, "d", DOC_TEXT, ChunkingVariant.C2)
    qdrant = QdrantClient(":memory:")
    index_chunks(qdrant, chunks, _simple_embed, {})

    def fail_rerank(_q: str, _docs: list[str]) -> list[float]:
        raise AssertionError("reranker must not be called on empty results")

    for mode in (SearchMode.DENSE, SearchMode.HYBRID, SearchMode.HYBRID_RERANK):
        rerank = fail_rerank if mode is SearchMode.HYBRID_RERANK else None
        hits = search(
            qdrant,
            _simple_embed,
            ChunkingVariant.C2,
            "missing-doc",
            "vote",
            5,
            mode=mode,
            rerank=rerank,
        )
        assert hits == []

    # Punctuation-only query has no BM25 tokens; hybrid search still works cleanly via dense branch.
    punct_hits = search(qdrant, _simple_embed, ChunkingVariant.C2, "d", "???", 2, mode="hybrid")
    assert len(punct_hits) == 2


def test_reranker_validation_and_invalid_mode(tmp_path: Path):
    chunks = _chunk_text(tmp_path, "d", DOC_TEXT, ChunkingVariant.C1)
    qdrant = QdrantClient(":memory:")
    index_chunks(qdrant, chunks, _simple_embed, {})

    with pytest.raises(ValueError, match="reranker"):
        search(qdrant, _simple_embed, ChunkingVariant.C1, "d", "vote", 2, mode="hybrid_rerank")

    with pytest.raises(ValueError, match="reranker returned"):
        search(
            qdrant,
            _simple_embed,
            ChunkingVariant.C1,
            "d",
            "vote",
            2,
            mode="hybrid_rerank",
            rerank=lambda _q, _docs: [0.5],
        )

    with pytest.raises(ValueError, match="bogus"):
        search(qdrant, _simple_embed, ChunkingVariant.C1, "d", "vote", 2, mode="bogus")


@pytest.mark.parametrize(
    ("filename", "mode"),
    [
        ("e2_r0.yaml", SearchMode.DENSE),
        ("e2_r1.yaml", SearchMode.HYBRID),
        ("e2_r2.yaml", SearchMode.HYBRID_RERANK),
    ],
)
def test_shipped_e2_configs(filename: str, mode: SearchMode):
    config = run.load_e2_config(Path(__file__).parents[1] / "configs" / filename)
    assert (config.variant, config.mode, config.k, config.qdrant_path) == (
        ChunkingVariant.C2,
        mode,
        10,
        "data/interim/e2/qdrant",
    )


def test_eval_run_e2_harness_r0_r1_r2(tmp_path: Path, monkeypatch):
    path = tmp_path / "d.txt"
    path.write_text(DOC_TEXT)
    parsed = parse_file(path, "d", DocumentSource.UPLOAD)
    chunks = chunk(parsed, ChunkingVariant.C2, lambda s: len(s.split()))
    qdrant = QdrantClient(path=str(tmp_path / "qdrant"))
    index_chunks(qdrant, chunks, _simple_embed, {})
    qdrant.close()

    by_title = {c.section_path[-1]: c.span for c in chunks if c.section_path}
    rows = [
        {
            "id": "q1",
            "document_id": "d",
            "question": "Qualified IPO",
            "dataset_version": "v1",
            "corpus_snapshot": "s1",
            "supporting_spans": [
                {
                    "start": by_title["Section 4.3 Conversion."].start,
                    "end": by_title["Section 4.3 Conversion."].end,
                }
            ],
        }
    ]
    (tmp_path / "generated.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (tmp_path / "test_documents.txt").write_text("")
    monkeypatch.setattr(run, "G2", tmp_path)
    monkeypatch.setattr(run, "qwen_embedder", lambda: _simple_embed)
    monkeypatch.setattr(run, "parsed_g1", lambda: [parsed])
    monkeypatch.setattr(run, "qwen_token_counter", lambda: lambda s: len(s.split()))

    for name, mode in (("r0", "dense"), ("r1", "hybrid"), ("r2", "hybrid_rerank")):
        (tmp_path / f"{name}.yaml").write_text(
            f"variant: c2\nmode: {mode}\nk: 1\nqdrant_path: {tmp_path / 'qdrant'}\n"
        )

    # R0 vs R1 must not load the reranker at all.
    monkeypatch.setattr(run, "qwen_reranker", lambda: pytest.fail("reranker was loaded"))
    out_r1 = tmp_path / "out_r1.json"
    run.main(
        [
            "--exp-id",
            "E2",
            "--dataset-version",
            "v1",
            "--corpus-snapshot",
            "s1",
            "--baseline",
            str(tmp_path / "r0.yaml"),
            "--proposed",
            str(tmp_path / "r1.yaml"),
            "--out",
            str(out_r1),
        ]
    )
    res_r1 = json.loads(out_r1.read_text())
    assert res_r1["exp_id"] == "E2"
    assert res_r1["n_cases"] == 1

    # R0 vs R2 loads the reranker and uses its scores.
    monkeypatch.setattr(
        run,
        "qwen_reranker",
        lambda: lambda _q, docs: [1.0 if "Qualified IPO" in d else 0.0 for d in docs],
    )
    out_r2 = tmp_path / "out_r2.json"
    run.main(
        [
            "--exp-id",
            "E2",
            "--dataset-version",
            "v1",
            "--corpus-snapshot",
            "s1",
            "--baseline",
            str(tmp_path / "r0.yaml"),
            "--proposed",
            str(tmp_path / "r2.yaml"),
            "--out",
            str(out_r2),
        ]
    )
    res_r2 = json.loads(out_r2.read_text())
    assert {m["name"]: m["proposed"] for m in res_r2["metrics"]} == {
        "recall@1": 1.0,
        "ndcg@1": 1.0,
    }


def test_bm25_sparse_vectors_are_deterministic_sorted_and_saturated():
    assert bm25_document_vector("") == models.SparseVector(indices=[], values=[])
    assert bm25_query_vector("!!!") == models.SparseVector(indices=[], values=[])

    once = bm25_document_vector("Qualified IPO")
    repeated = bm25_document_vector("qualified ipo qualified ipo qualified ipo")
    query = bm25_query_vector("QUALIFIED IPO")

    assert once.indices == repeated.indices == query.indices
    assert once.indices == sorted(set(once.indices))
    assert query.values == [1.0] * len(query.indices)
    # Higher term frequency increases BM25 TF weight sublinearly (saturation).
    assert repeated.values[0] > once.values[0]
    assert repeated.values[0] < 3.0 * once.values[0]


def test_reranker_receives_c2_contextual_header(tmp_path: Path):
    chunks = _chunk_text(tmp_path, "d", DOC_TEXT, ChunkingVariant.C2)
    qdrant = QdrantClient(":memory:")
    index_chunks(qdrant, chunks, _simple_embed, {})

    received: list[str] = []

    def inspect_rerank(_query: str, docs: list[str]) -> list[float]:
        received.extend(docs)
        return [1.0 if "Qualified IPO" in d else 0.0 for d in docs]

    hits = search(
        qdrant,
        _simple_embed,
        ChunkingVariant.C2,
        "d",
        "Qualified IPO",
        1,
        mode="hybrid_rerank",
        rerank=inspect_rerank,
    )
    assert len(hits) == 1
    assert any(c.header and c.header in doc for c in chunks for doc in received)


def test_eval_run_e2_fails_fast_on_collection_without_sparse_vectors(tmp_path: Path, monkeypatch):
    path = tmp_path / "d.txt"
    path.write_text(DOC_TEXT)
    parsed = parse_file(path, "d", DocumentSource.UPLOAD)
    qdrant = QdrantClient(path=str(tmp_path / "qdrant"))
    _create_legacy_dense_only_collection(qdrant, ChunkingVariant.C2)
    qdrant.close()

    rows = [
        {
            "id": "q1",
            "document_id": "d",
            "question": "Legacy",
            "dataset_version": "v1",
            "corpus_snapshot": "s1",
            "supporting_spans": [{"start": 0, "end": 10}],
        }
    ]
    (tmp_path / "generated.jsonl").write_text(json.dumps(rows[0]) + "\n")
    (tmp_path / "test_documents.txt").write_text("")
    monkeypatch.setattr(run, "G2", tmp_path)
    monkeypatch.setattr(run, "qwen_embedder", lambda: pytest.fail("embedder was loaded"))
    monkeypatch.setattr(run, "qwen_reranker", lambda: pytest.fail("reranker was loaded"))
    monkeypatch.setattr(run, "parsed_g1", lambda: [parsed])
    monkeypatch.setattr(run, "qwen_token_counter", lambda: lambda s: len(s.split()))

    (tmp_path / "r1.yaml").write_text(
        f"variant: c2\nmode: hybrid\nk: 1\nqdrant_path: {tmp_path / 'qdrant'}\n"
    )
    with pytest.raises(SystemExit, match="re-index needed"):
        run.main(
            [
                "--exp-id",
                "E2",
                "--dataset-version",
                "v1",
                "--corpus-snapshot",
                "s1",
                "--baseline",
                str(tmp_path / "r1.yaml"),
                "--proposed",
                str(tmp_path / "r1.yaml"),
                "--out",
                str(tmp_path / "out.json"),
            ]
        )
