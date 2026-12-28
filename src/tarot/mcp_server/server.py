import os
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import ValidationError
from qdrant_client import QdrantClient

from tarot.ingest.chunk import chunk, qwen_token_counter
from tarot.ingest.index import Embedder, index_chunks, qwen_embedder
from tarot.ingest.parse import Store, parse_and_store
from tarot.ontology import CLAUSE_ADAPTER, ClauseType, expand, match_patterns
from tarot.retrieval.search import Hit, search
from tarot.schemas import ChunkingVariant, DocumentSource, TarotModel, sha256_hex

SUFFIXES = {".htm", ".html", ".txt"}


@dataclass
class Deps:
    store: Store
    qdrant: QdrantClient
    embed: Embedder
    count_tokens: Callable[[str], int]
    variant: ChunkingVariant
    upload_dir: Path


def default_deps() -> Deps:
    return Deps(
        Store(Path(os.environ.get("TAROT_DB", "data/tarot.db"))),
        QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333")),
        qwen_embedder(),
        qwen_token_counter(),
        ChunkingVariant(os.environ.get("TAROT_VARIANT", "c2")),
        Path(os.environ.get("TAROT_UPLOAD_DIR", "data/uploads")),
    )


class IngestResult(TarotModel):
    document_id: str
    chunks: int
    embedded: int
    skipped: int


class SearchResult(TarotModel):
    document_id: str
    hits: list[Hit]


class PatternHit(TarotModel):
    id: str
    description: str
    reads: list[ClauseType]


class GraphResult(TarotModel):
    patterns: list[PatternHit]
    expansions: dict[ClauseType, list[ClauseType]]


def build_server(deps_factory: Callable[[], Deps] = default_deps) -> MCPServer:
    deps = cache(deps_factory)  # lazy: query_graph never loads torch
    # shortcut: async tools keep sqlite on one thread but block the loop while embedding
    mcp = MCPServer("term-sheet-tarot")

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    async def ingest_document(path: str, document_id: str | None = None) -> IngestResult:
        """Parse, chunk and index an upload. Re-using an upload's document ID replaces that upload;
        IDs of other documents, and any ID starting with "edgar-", are refused."""
        d = deps()
        p = Path(path).resolve()
        # the server must not read arbitrary files on its host, only what was uploaded
        if not p.is_relative_to(d.upload_dir.resolve()):
            raise ValueError(f"{path}: outside the upload directory {d.upload_dir}")
        if not p.is_file() or p.suffix.lower() not in SUFFIXES:
            raise ValueError(f"{path}: not an existing .htm/.html/.txt file")
        document_id = document_id or f"upload-{sha256_hex(p.read_bytes())[:12]}"
        if document_id.lower().startswith("edgar-"):
            raise ToolError(f"{document_id!r} uses the reserved prefix 'edgar-'")
        # Store.get hides rows from older parsers, which put() would overwrite
        row = d.store.db.execute(
            "SELECT json_extract(document_json, '$.source') FROM documents WHERE document_id = ?",
            (document_id,),
        ).fetchone()
        if row is not None and row[0] != DocumentSource.UPLOAD:
            # ToolError because the MCP SDK hides the text of any other exception from the client
            raise ToolError(f"{document_id!r} belongs to a document that is not an upload")
        parsed, _ = parse_and_store(d.store, p, document_id, DocumentSource.UPLOAD)
        chunks = chunk(parsed, d.variant, d.count_tokens)
        embedded = index_chunks(
            d.qdrant, chunks, d.embed, {}, variant=d.variant, document_ids=[document_id]
        )
        return IngestResult(
            document_id=document_id,
            chunks=len(chunks),
            embedded=embedded,
            skipped=len(chunks) - embedded,
        )

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def search_document(document_id: str, query: str, k: int = 5) -> SearchResult:
        """Dense search within one document."""
        d = deps()
        return SearchResult(
            document_id=document_id,
            hits=search(d.qdrant, d.embed, d.variant, document_id, query, k),
        )

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    def query_graph(clauses: list[dict]) -> GraphResult:
        """Match risk patterns and expansion edges for extracted clauses."""
        try:
            parsed = [CLAUSE_ADAPTER.validate_python(c) for c in clauses]
        except ValidationError as e:
            raise ValueError(f"invalid clause: {e}") from e
        return GraphResult(
            patterns=[
                PatternHit(id=p.id, description=p.description, reads=list(p.reads))
                for p in match_patterns(parsed)
            ],
            expansions={t: sorted(expand(t)) for t in sorted({c.clause_type for c in parsed})},
        )

    return mcp
