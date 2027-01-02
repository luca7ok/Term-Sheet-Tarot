import json
import math
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

import pytest
from qdrant_client import QdrantClient, models

from eval import run
from tarot.ingest import index as index_module
from tarot.ingest.chunk import chunk
from tarot.ingest.index import (
    SPARSE_VECTOR_NAME,
    bm25_document_vector,
    bm25_query_vector,
    index_chunks,
)
from tarot.ingest.parse import parse_file
from tarot.retrieval import index_g1
from tarot.retrieval.search import (
    DEFAULT_MODE,
    RERANK_INSTRUCTION,
    RERANKER_MODEL,
    RRF_LIMIT,
    SearchMode,
    qwen_reranker,
    search,
)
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

    # Dense is the default: a legacy collection keeps accepting new and changed documents.
    chunks = _chunk_text(tmp_path, "new", DOC_TEXT, ChunkingVariant.C2)
    assert index_chunks(qdrant, chunks, _simple_embed, {}) == len(chunks)
    changed = _chunk_text(
        tmp_path, "new", DOC_TEXT.replace("one vote", "two votes"), chunks[0].variant
    )
    assert index_chunks(qdrant, changed, _simple_embed, {}) > 0
    hits = search(qdrant, _simple_embed, ChunkingVariant.C2, "new", "vote", 10)
    assert len(hits) == len(changed)
    assert any("two votes" in h.text for h in hits)
    with pytest.raises(ValueError, match="python -m tarot.ingest.index --variants c2"):
        search(qdrant, _simple_embed, ChunkingVariant.C2, "new", "vote", 5, mode="hybrid")

    # Deleting a document from a legacy dense-only collection still succeeds.
    assert (
        index_chunks(qdrant, [], _simple_embed, {}, variant=ChunkingVariant.C2, document_ids=["d"])
        == 0
    )
    assert qdrant.count("chunks_c2").count == len(changed)


def test_rebuild_then_hybrid_search_keeps_every_document(tmp_path: Path):
    qdrant = QdrantClient(path=str(tmp_path / "qdrant"))
    _create_legacy_dense_only_collection(qdrant, ChunkingVariant.C2)
    chunks = _chunk_text(tmp_path, "new", DOC_TEXT, ChunkingVariant.C2)
    index_chunks(qdrant, chunks, _simple_embed, {})
    qdrant.close()

    index_module.main(
        ["--variants", "c2", "--qdrant-path", str(tmp_path / "qdrant")], embed=_simple_embed
    )

    qdrant = QdrantClient(path=str(tmp_path / "qdrant"))
    hits = search(
        qdrant, _simple_embed, ChunkingVariant.C2, "new", "Qualified IPO", 1, mode="hybrid"
    )
    assert "Qualified IPO" in hits[0].text
    legacy = search(qdrant, _simple_embed, ChunkingVariant.C2, "d", "legacy", 1, mode="hybrid")
    assert [h.text for h in legacy] == ["Legacy text"]
    # Rebuilt points carry the current fingerprint, so nothing is embedded again.
    assert index_chunks(qdrant, chunks, _simple_embed, {}) == 0
    qdrant.close()


def test_half_rebuilt_collection_still_raises_reindex_needed():
    qdrant = QdrantClient(":memory:")
    _create_legacy_dense_only_collection(qdrant, ChunkingVariant.C2)

    def crash(_texts: list[str]) -> list[list[float]]:
        raise RuntimeError("embedder crashed")

    with pytest.raises(RuntimeError, match="embedder crashed"):
        index_module.rebuild_collection(qdrant, ChunkingVariant.C2, crash)
    with pytest.raises(ValueError, match="re-index needed"):
        search(qdrant, _simple_embed, ChunkingVariant.C2, "d", "legacy", 5, mode="hybrid")


def test_rebuild_of_a_missing_collection_fails(tmp_path: Path):
    with pytest.raises(SystemExit, match="no chunks_c2 collection"):
        index_module.main(
            ["--variants", "c2", "--qdrant-path", str(tmp_path / "qdrant")], embed=_simple_embed
        )


def test_index_g1_fails_on_a_collection_without_bm25(tmp_path: Path, monkeypatch):
    qdrant = QdrantClient(path=str(tmp_path / "qdrant"))
    _create_legacy_dense_only_collection(qdrant, ChunkingVariant.C2)
    qdrant.close()
    monkeypatch.setattr(index_g1, "parsed_g1", lambda: [])
    monkeypatch.setattr(index_g1, "qwen_embedder", lambda: _simple_embed)
    monkeypatch.setattr(index_g1, "qwen_token_counter", lambda: lambda s: len(s.split()))

    with pytest.raises(ValueError, match="re-index needed"):
        index_g1.main(["--qdrant-path", str(tmp_path / "qdrant"), "--variants", "c2"])


def test_bm25_scheme_change_makes_the_index_stale(tmp_path: Path, monkeypatch):
    path = tmp_path / "d.txt"
    path.write_text(DOC_TEXT)
    parsed = parse_file(path, "d", DocumentSource.UPLOAD)
    chunks = chunk(parsed, ChunkingVariant.C2, lambda s: len(s.split()))
    monkeypatch.setattr(run, "parsed_g1", lambda: [parsed])
    monkeypatch.setattr(run, "qwen_token_counter", lambda: lambda s: len(s.split()))
    qdrant = QdrantClient(":memory:")
    with monkeypatch.context() as old:
        old.setattr(index_module, "BM25_SCHEME", "older", raising=False)
        index_chunks(qdrant, chunks, _simple_embed, {})

    with pytest.raises(SystemExit, match="does not match the current corpus"):
        run.require_current_index(qdrant, [{"document_id": "d"}], ChunkingVariant.C2)
    assert index_chunks(qdrant, chunks, _simple_embed, {}) == len(chunks)
    run.require_current_index(qdrant, [{"document_id": "d"}], ChunkingVariant.C2)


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

    # hybrid_rerank caps the RRF candidate pool at RRF_LIMIT=50 even when k > 50.
    capped_sizes: list[int] = []

    def count_and_score(_query: str, docs: list[str]) -> list[float]:
        capped_sizes.append(len(docs))
        return [float(idx) for idx in range(len(docs))]

    capped_hits = search(
        qdrant,
        lambda texts: [[1.0, 0.0] for _ in texts],
        ChunkingVariant.C2,
        "big",
        "governance",
        100,
        mode="hybrid_rerank",
        rerank=count_and_score,
    )
    assert capped_sizes == [RRF_LIMIT]
    assert len(capped_hits) == RRF_LIMIT

    # k larger than RRF_LIMIT and total chunks still returns all 60 chunks cleanly in hybrid mode.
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


def test_hybrid_prefetch_uses_50_not_default_10():
    # Build 20 chunks so rank 15 is outside Qdrant's default prefetch limit (10)
    # but inside RRF_LIMIT (50) on both dense and BM25 branches.
    texts: list[str] = []
    for i in range(14):
        # Chunks 0..13: BM25 ranks 1..14 for "ratchet", low dense score.
        texts.append(f"Filler {i}: " + " ".join(["ratchet"] * (20 - i)))
    # Chunk 14 (target): BM25 rank 15 ("ratchet" once), dense rank 6.
    texts.append("Target clause defines ratchet adjustment.")
    # Chunk 15 (rival): absent from BM25, dense rank 5 (ahead of target on dense alone).
    texts.append("Rival clause covers general board governance.")
    # Chunks 16..19: absent from BM25, dense ranks 1..4.
    for i in range(4):
        texts.append(f"Header filler {i} on corporate bylaws.")

    chunks = [
        Chunk(
            chunk_id=uuid5(NAMESPACE_URL, f"pf:{i}"),
            document_id="pf",
            variant=ChunkingVariant.C2,
            section_path=[f"Section {i}"],
            span=Span(start=i * 200, end=i * 200 + len(text)),
            text=text,
            header=f"Charter — Section {i}",
            content_hash=sha256_hex(text),
        )
        for i, text in enumerate(texts)
    ]

    def rank_angle(rank: int) -> list[float]:
        # Higher rank number -> larger angle from [1.0, 0.0] -> lower cosine similarity.
        theta = rank * 0.06
        return [math.cos(theta), math.sin(theta)]

    def dense_by_role(batch: list[str]) -> list[list[float]]:
        out = []
        for t in batch:
            if t.startswith("Instruct:"):
                out.append([1.0, 0.0])
            elif "Header filler " in t:
                idx = int(t.split("Header filler ")[1].split()[0])
                out.append(rank_angle(idx + 1))  # dense ranks 1..4
            elif "Rival clause" in t:
                out.append(rank_angle(5))  # dense rank 5
            elif "Target clause" in t:
                out.append(rank_angle(6))  # dense rank 6
            else:
                idx = int(t.split("Filler ")[1].split(":")[0])
                out.append(rank_angle(7 + idx))  # dense ranks 7..20
        return out

    qdrant = QdrantClient(":memory:")
    index_chunks(qdrant, chunks, dense_by_role, {})

    # 1. Verify sparse prefetch retrieves past rank 10:
    # With sparse limit=50: target RRF = 1/7 + 1/16 = 0.2054 > rival RRF = 1/6 = 0.1667.
    # If sparse limit defaulted to 10: target would drop to 1/7 = 0.1429 < rival 0.1667.
    hits = search(qdrant, dense_by_role, ChunkingVariant.C2, "pf", "ratchet", 20, mode="hybrid")
    ids = [h.chunk_id for h in hits]
    target_id = str(chunks[14].chunk_id)
    rival_id = str(chunks[15].chunk_id)
    assert ids.index(target_id) < ids.index(rival_id)

    # 2. Verify dense prefetch retrieves past rank 10 when sparse returns 0 matches:
    # With dense limit=50: all 20 chunks are returned; with limit=10 only 10 would be returned.
    dense_only_hits = search(
        qdrant, dense_by_role, ChunkingVariant.C2, "pf", "unmatchedtoken", 20, mode="hybrid"
    )
    assert len(dense_only_hits) == 20
    assert str(chunks[13].chunk_id) in {h.chunk_id for h in dense_only_hits}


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


def _fake_ml_modules(*, mps: bool = False, cuda: bool = False):
    """Build lightweight pure-Python stand-ins for torch and transformers."""
    calls: dict[str, object] = {
        "tokenizer_kwargs": None,
        "model_kwargs": None,
        "moved_to": [],
        "eval_called": False,
        "float_casts": 0,
        "batches": [],
        "pad_calls": [],
        "pairs_seen": [],
    }

    class FakeTensor:
        def __init__(self, data, *, is_float: bool = False):
            self.data = data
            self.is_float = is_float

        def to(self, device: str):
            cast_list = calls["moved_to"]
            assert isinstance(cast_list, list)
            cast_list.append(device)
            return self

        def float(self):
            count = calls["float_casts"]
            assert isinstance(count, int)
            calls["float_casts"] = count + 1
            return FakeTensor(self.data, is_float=True)

        def __getitem__(self, item):
            if isinstance(item, tuple) and len(item) == 3:
                rows, seq_idx, vocab_idx = item
                assert rows == slice(None) and seq_idx == -1 and vocab_idx == slice(None)
                return FakeTensor([seq[-1] for seq in self.data])
            if isinstance(item, tuple) and len(item) == 2:
                rows, col = item
                assert rows == slice(None)
                return FakeTensor([row[col] for row in self.data])
            raise TypeError(f"unsupported index {item!r}")

        def exp(self):
            return FakeTensor([math.exp(x) for x in self.data], is_float=self.is_float)

        def tolist(self):
            return list(self.data)

    def fake_stack(tensors, dim: int):
        assert dim == 1
        return FakeTensor([[a, b] for a, b in zip(tensors[0].data, tensors[1].data, strict=True)])

    def fake_log_softmax(tensor: FakeTensor, dim: int):
        assert dim == 1
        assert tensor.is_float is True
        out = []
        for row in tensor.data:
            m = max(row)
            lse = m + math.log(sum(math.exp(v - m) for v in row))
            out.append([v - lse for v in row])
        return FakeTensor(out, is_float=True)

    fake_torch = SimpleNamespace(
        float16="float16",
        bfloat16="bfloat16",
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: mps)),
        cuda=SimpleNamespace(is_available=lambda: cuda),
        no_grad=lambda: nullcontext(),
        stack=fake_stack,
        nn=SimpleNamespace(functional=SimpleNamespace(log_softmax=fake_log_softmax)),
    )

    class FakeTokenizer:
        def __init__(self):
            self.vocab = {"no": 0, "yes": 1}

        def convert_tokens_to_ids(self, token: str) -> int:
            return self.vocab[token]

        def encode(self, text: str, add_special_tokens: bool = True) -> list[int]:
            assert add_special_tokens is False
            return [101, 102] if "system" in text else [201, 202]

        def __call__(
            self,
            pairs: list[str],
            *,
            padding: bool,
            truncation: str,
            return_attention_mask: bool,
            max_length: int,
        ) -> dict[str, list[list[int]]]:
            assert padding is False
            assert truncation == "longest_first"
            assert return_attention_mask is False
            assert max_length == 8192 - 4
            pairs_seen = calls["pairs_seen"]
            assert isinstance(pairs_seen, list)
            pairs_seen.extend(pairs)
            # Encode a signal token: 99 if "STRONG" in doc, 50 if "MID", 10 otherwise.
            ids = []
            for p in pairs:
                if "STRONG" in p:
                    ids.append([99, 99])
                elif "MID" in p:
                    ids.append([50])
                else:
                    ids.append([10])
            return {"input_ids": ids}

        def pad(
            self,
            encoded: dict[str, list[list[int]]],
            *,
            padding: bool,
            return_tensors: str,
        ) -> dict[str, FakeTensor]:
            assert padding is True
            assert return_tensors == "pt"
            pad_calls = calls["pad_calls"]
            assert isinstance(pad_calls, list)
            pad_calls.append([list(row) for row in encoded["input_ids"]])
            width = max(len(row) for row in encoded["input_ids"])
            # Left-pad with 0s.
            padded = [[0] * (width - len(row)) + row for row in encoded["input_ids"]]
            return {"input_ids": FakeTensor(padded)}

    class FakeModel:
        def to(self, device: str):
            calls["model_device"] = device
            return self

        def eval(self):
            calls["eval_called"] = True
            return self

        def __call__(self, *, input_ids: FakeTensor, logits_to_keep: int = 0, use_cache=None):
            # Only the last position is read, so the model must not compute or cache the rest.
            assert logits_to_keep == 1
            assert use_cache is False
            batches = calls["batches"]
            assert isinstance(batches, list)
            batches.append(input_ids.data)
            # Produce [batch, seq=1, vocab=2] logits where last-token [no, yes] reflects signal.
            logits = []
            for row in input_ids.data:
                if 99 in row:
                    pair = [-1.0, 2.0]  # high P(yes)
                elif 50 in row:
                    pair = [0.0, 0.0]  # 0.5
                else:
                    pair = [2.0, -1.0]  # low P(yes)
                logits.append([pair])
            return SimpleNamespace(logits=FakeTensor(logits))

    class FakeAutoTokenizer:
        @staticmethod
        def from_pretrained(name: str, **kwargs):
            calls["tokenizer_name"] = name
            calls["tokenizer_kwargs"] = kwargs
            return FakeTokenizer()

    class FakeAutoModelForCausalLM:
        @staticmethod
        def from_pretrained(name: str, **kwargs):
            calls["model_name"] = name
            calls["model_kwargs"] = kwargs
            return FakeModel()

    fake_transformers = SimpleNamespace(
        AutoTokenizer=FakeAutoTokenizer,
        AutoModelForCausalLM=FakeAutoModelForCausalLM,
    )
    return fake_torch, fake_transformers, calls


def test_qwen_reranker_requires_gpu_unless_allow_cpu(monkeypatch):
    fake_torch, fake_transformers, _ = _fake_ml_modules(mps=False, cuda=False)
    monkeypatch.setattr(
        "tarot.retrieval.search.importlib.import_module",
        lambda name: {"torch": fake_torch, "transformers": fake_transformers}[name],
    )
    with pytest.raises(RuntimeError, match="no MPS or CUDA device"):
        qwen_reranker()


@pytest.mark.parametrize(
    ("mps", "cuda", "allow_cpu", "expected_device", "expected_dtype"),
    [
        (True, False, False, "mps", "float16"),
        (False, True, False, "cuda", "bfloat16"),
        (False, False, True, "cpu", None),
    ],
)
def test_qwen_reranker_device_pinning_batching_and_scoring(
    monkeypatch,
    mps: bool,
    cuda: bool,
    allow_cpu: bool,
    expected_device: str,
    expected_dtype: str | None,
):
    fake_torch, fake_transformers, calls = _fake_ml_modules(mps=mps, cuda=cuda)
    monkeypatch.setattr(
        "tarot.retrieval.search.importlib.import_module",
        lambda name: {"torch": fake_torch, "transformers": fake_transformers}[name],
    )

    rerank = qwen_reranker(batch_size=2, allow_cpu=allow_cpu)

    assert calls["tokenizer_name"] == RERANKER_MODEL.name
    assert calls["tokenizer_kwargs"] == {
        "padding_side": "left",
        "revision": RERANKER_MODEL.version,
    }
    assert calls["model_name"] == RERANKER_MODEL.name
    expected_model_kwargs: dict[str, object] = {"revision": RERANKER_MODEL.version}
    if expected_dtype is not None:
        expected_model_kwargs["dtype"] = expected_dtype
    assert calls["model_kwargs"] == expected_model_kwargs
    assert calls["model_device"] == expected_device
    assert calls["eval_called"] is True

    # Empty list short-circuits without touching the model.
    assert rerank("Qualified IPO", []) == []
    assert calls["batches"] == []

    # Three docs with batch_size=2 splits into 2 forward passes (sizes 2 and 1).
    docs = ["WEAK doc", "STRONG doc", "MID doc"]
    scores = rerank("Qualified IPO", docs)

    assert len(calls["batches"]) == 2
    assert [len(b) for b in calls["batches"]] == [2, 1]
    assert calls["moved_to"] == [expected_device, expected_device]
    assert calls["float_casts"] == 2

    # Verify prompt formatting and prefix/suffix wrapping + left-padding.
    assert calls["pairs_seen"] == [
        f"<Instruct>: {RERANK_INSTRUCTION}\n<Query>: Qualified IPO\n<Document>: {doc}"
        for doc in docs
    ]
    assert calls["pad_calls"][0] == [
        [101, 102, 10, 201, 202],
        [101, 102, 99, 99, 201, 202],
    ]
    # Left-padding pads the shorter sequence on the left with 0.
    assert calls["batches"][0][0] == [0, 101, 102, 10, 201, 202]
    assert calls["batches"][0][1] == [101, 102, 99, 99, 201, 202]

    # Exact log_softmax([no, yes])[:, 1].exp() == sigmoid(yes - no).
    expected_scores = [
        1.0 / (1.0 + math.exp(3.0)),  # WEAK: no=2, yes=-1
        1.0 / (1.0 + math.exp(-3.0)),  # STRONG: no=-1, yes=2
        0.5,  # MID: no=0, yes=0
    ]
    assert scores == pytest.approx(expected_scores)
    assert scores[1] > scores[2] > scores[0]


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
