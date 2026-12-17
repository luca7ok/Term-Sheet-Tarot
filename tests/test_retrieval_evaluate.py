import json
from collections import Counter
from math import log2

import pytest
from qdrant_client import QdrantClient

from tarot.ingest.chunk import chunk
from tarot.ingest.index import index_chunks
from tarot.ingest.parse import parse_file
from tarot.retrieval.evaluate import evaluate, load_split, ndcg_at_k, recall_at_k, relevant
from tarot.retrieval.index_g1 import parsed_g1
from tarot.schemas import ChunkingVariant, DocumentSource, Span

TEXT = (
    "ARTICLE IV\nSection 4.1 Liquidation. The holders receive the preference.\n\n"
    "Section 4.2 Voting. Each share has one vote on every matter.\n"
)


def s(start, end):
    return Span(start=start, end=end)


def test_metrics_hand_example():
    gold = [s(10, 20), s(50, 60)]
    ranked = [s(0, 5), s(15, 30), s(45, 55)]
    doc = [*ranked, s(70, 80)]
    assert not relevant(s(20, 30), gold)
    assert recall_at_k(gold, ranked, 2) == 0.5
    assert recall_at_k(gold, ranked, 3) == 1.0
    hit2, hit3 = 1 / log2(3), 1 / log2(4)
    assert ndcg_at_k(gold, ranked, doc, 2) == pytest.approx(hit2 / (1 + hit2))
    assert ndcg_at_k(gold, ranked, doc, 3) == pytest.approx((hit2 + hit3) / (1 + hit2))


def embed(texts):
    return [[1.0, 0.0] if "vot" in t.lower() else [0.0, 1.0] for t in texts]


def test_evaluate_scores_the_server_search(tmp_path):
    (tmp_path / "d.txt").write_text(TEXT)
    parsed = parse_file(tmp_path / "d.txt", "d", DocumentSource.UPLOAD)
    chunks = chunk(parsed, ChunkingVariant.C1, lambda t: len(t.split()))
    qdrant = QdrantClient(":memory:")
    index_chunks(qdrant, chunks, embed, {})
    by_title = {c.section_path[-1]: c.span for c in chunks}

    def row(title):
        span = by_title[title]
        return {
            "document_id": "d",
            "question": "How do shares vote?",
            "supporting_spans": [{"chunk_id": None, "start": span.start, "end": span.end}],
        }

    voting, liquidation = row("Section 4.2 Voting."), row("Section 4.1 Liquidation.")
    assert evaluate(qdrant, embed, [voting], ChunkingVariant.C1, 1) == {
        "questions": 1,
        "recall@1": 1.0,
        "ndcg@1": 1.0,
        "chunks_per_document": len(chunks),
        "relevant_chunks_per_question": 1,
    }
    assert evaluate(qdrant, embed, [liquidation], ChunkingVariant.C1, 1)["recall@1"] == 0.0
    with pytest.raises(ValueError, match="no chunks"):
        evaluate(qdrant, embed, [{**voting, "document_id": "other"}], ChunkingVariant.C1, 1)


def test_load_split_partitions_by_test_documents(tmp_path):
    rows = [{"document_id": d, "question": d} for d in ("a", "b", "c")]
    (tmp_path / "generated.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (tmp_path / "test_documents.txt").write_text("b\n")
    assert [r["document_id"] for r in load_split(tmp_path, "dev")] == ["a", "c"]
    assert [r["document_id"] for r in load_split(tmp_path, "test")] == ["b"]


def test_g1_corpus_is_what_the_parser_makes_from_the_same_text(tmp_path):
    docs = parsed_g1()
    for d in docs:
        path = tmp_path / f"{d.document.document_id}.txt"
        path.write_text(d.text)
        parsed = parse_file(path, d.document.document_id, DocumentSource.UPLOAD)
        assert (parsed.text, parsed.headings) == (d.text, d.headings)
    assert Counter(d.document.kind for d in docs) == {"charter": 20, "voting_agreement": 10}
