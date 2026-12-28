import hashlib
import subprocess
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client
from qdrant_client import QdrantClient

from tarot.ingest.chunk import chunk
from tarot.ingest.index import index_chunks
from tarot.ingest.parse import PARSER_VERSION, Store, parse_and_store
from tarot.mcp_server.server import Deps, build_server
from tarot.schemas import ChunkingVariant, DocumentSource, EdgarMetadata

TEXT = (
    "ARTICLE IV\nSection 4.1 Liquidation. The holders receive the preference.\n\n"
    "Section 4.2 Voting. Each share has one vote on every matter.\n"
)
RATCHET = {
    "clause_type": "anti_dilution",
    "method": "full_ratchet",
    "pay_to_play": False,
}


def embed(texts):
    return [list(hashlib.sha256(t.encode()).digest()[:8]) for t in texts]


def make_deps(tmp_path):
    return Deps(
        Store(tmp_path / "t.db"),
        QdrantClient(":memory:"),
        embed,
        lambda s: len(s.split()),
        ChunkingVariant.C2,
        tmp_path,
    )


def session(tmp_path, body, deps=None):
    deps = deps or make_deps(tmp_path)

    async def run():
        async with Client(build_server(lambda: deps)) as client:
            return await body(client)

    return anyio.run(run)


def test_tools_listed(tmp_path):
    async def body(client):
        assert {t.name for t in (await client.list_tools()).tools} == {
            "ingest_document",
            "search_document",
            "query_graph",
        }

    session(tmp_path, body)


def test_ingest_then_search_is_isolated_and_idempotent(tmp_path):
    async def body(client):
        for name in ("a", "b"):
            (tmp_path / f"{name}.txt").write_text(TEXT.replace("one vote", f"one vote in {name}"))
        first = await client.call_tool("ingest_document", {"path": str(tmp_path / "a.txt")})
        assert first.structured_content["embedded"] == first.structured_content["chunks"] > 0
        again = await client.call_tool("ingest_document", {"path": str(tmp_path / "a.txt")})
        assert again.structured_content["embedded"] == 0
        assert again.structured_content["skipped"] == first.structured_content["chunks"]
        await client.call_tool(
            "ingest_document", {"path": str(tmp_path / "b.txt"), "document_id": "b"}
        )
        doc_id = first.structured_content["document_id"]
        assert doc_id.startswith("upload-")
        res = await client.call_tool("search_document", {"document_id": doc_id, "query": "voting"})
        assert res.structured_content["hits"]
        assert {h["text"] for h in res.structured_content["hits"]} >= {
            "Section 4.2 Voting. Each share has one vote in a on every matter."
        }
        assert not any("in b" in h["text"] for h in res.structured_content["hits"])

    session(tmp_path, body)


def test_ingest_rejects_bad_path(tmp_path):
    async def body(client):
        (tmp_path / "x.pdf").write_text("x")
        outside = tmp_path.parent / "outside.txt"
        outside.write_text("Section 1.1 Dividends. secret")
        for p in (
            tmp_path / "missing.txt",
            tmp_path / "x.pdf",
            outside,
            tmp_path / "../outside.txt",
        ):
            res = await client.call_tool("ingest_document", {"path": str(p)})
            assert res.is_error

    session(tmp_path, body)


def test_query_graph_matches_full_ratchet(tmp_path):
    async def body(client):
        res = await client.call_tool("query_graph", {"clauses": [RATCHET]})
        assert [p["id"] for p in res.structured_content["patterns"]] == [
            "full_ratchet_no_pay_to_play"
        ]
        assert "anti_dilution" in res.structured_content["expansions"]

    session(tmp_path, body)


def test_query_graph_rejects_invalid_clause(tmp_path):
    async def body(client):
        res = await client.call_tool("query_graph", {"clauses": [{"clause_type": "nope"}]})
        assert res.is_error

    session(tmp_path, body)


def snapshot(deps):
    rows = deps.store.db.execute("SELECT * FROM documents").fetchall()
    if not deps.qdrant.collection_exists("chunks_c2"):
        return rows, []
    points, _ = deps.qdrant.scroll("chunks_c2", limit=100, with_vectors=True)
    return rows, points


def assert_upload_refused(tmp_path, deps, document_id, message):
    before = snapshot(deps)
    (tmp_path / "new.txt").write_text("Section 1.1 Dividends. Replacement text.")

    async def body(client):
        res = await client.call_tool(
            "ingest_document", {"path": str(tmp_path / "new.txt"), "document_id": document_id}
        )
        assert res.is_error
        assert message in res.content[0].text

    session(tmp_path, body, deps)
    assert snapshot(deps) == before


@pytest.mark.parametrize("parser_version", [PARSER_VERSION, "out-of-date"])
def test_upload_cannot_replace_edgar_document(tmp_path, parser_version):
    deps = make_deps(tmp_path)
    path = tmp_path / "filing.txt"
    path.write_text(TEXT)
    edgar = EdgarMetadata(
        cik="0001234567",
        accession_number="0001234567-20-000001",
        company_name="Acme",
        form_type="8-K",
        filing_date="2020-01-01",
        exhibit="EX-3.1",
    )
    parsed, _ = parse_and_store(deps.store, path, "filing-1", DocumentSource.EDGAR, edgar)
    chunks = chunk(parsed, deps.variant, deps.count_tokens)
    assert index_chunks(deps.qdrant, chunks, embed, {"filing-1": edgar}) > 0
    with deps.store.db as db:
        db.execute("UPDATE documents SET parser_version = ?", (parser_version,))
    assert_upload_refused(tmp_path, deps, "filing-1", "'filing-1' belongs to a document")


@pytest.mark.parametrize("document_id", ["edgar-new", "EDGAR-new"])
def test_upload_cannot_claim_crawler_id(tmp_path, document_id):
    message = f"{document_id!r} uses the reserved prefix"
    assert_upload_refused(tmp_path, make_deps(tmp_path), document_id, message)


def test_reupload_replaces_text_and_chunks(tmp_path):
    async def body(client):
        for text in ("Section 1.1 Voting. Old terms.", "Section 1.1 Voting. New terms."):
            (tmp_path / "a.txt").write_text(text)
            args = {"path": str(tmp_path / "a.txt"), "document_id": "mine"}
            assert not (await client.call_tool("ingest_document", args)).is_error
            res = await client.call_tool("search_document", {"document_id": "mine", "query": "v"})
            assert [h["text"] for h in res.structured_content["hits"]] == [text]

    session(tmp_path, body)


@pytest.mark.parametrize("path", ["data/uploads/x.pdf", "data/uploads/quarantine/x.pdf"])
def test_uploads_are_git_ignored(path):
    root = Path(__file__).parents[1]
    assert subprocess.run(["git", "check-ignore", "-q", path], cwd=root).returncode == 0
