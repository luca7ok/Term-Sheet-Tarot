import argparse
import json
import re
from pathlib import Path

from qdrant_client import QdrantClient

from tarot.ingest.chunk import chunk, qwen_token_counter
from tarot.ingest.index import index_chunks, qwen_embedder, require_sparse_vector
from tarot.ingest.parse import ParsedDocument, find_headings
from tarot.schemas import ChunkingVariant, Document, DocumentSource, FileType, sha256_hex

G1 = Path("data/golden/g1_extraction/g1.json")
EXHIBIT_RE = re.compile(r"ex(?:hibit|v)?-?(\d)")


def kind(document_id: str) -> str:
    return "charter" if EXHIBIT_RE.findall(document_id)[-1] == "3" else "voting_agreement"


def parsed_g1(path: Path = G1) -> list[ParsedDocument]:
    texts = {t["data"]["document_id"]: t["data"]["text"] for t in json.loads(path.read_text())}
    return [
        ParsedDocument(
            document=Document(
                document_id=d,
                source=DocumentSource.UPLOAD,
                file_type=FileType.TXT,
                content_hash=sha256_hex(text),
                kind=kind(d),
            ),
            text=text,
            headings=find_headings(text),
        )
        for d, text in sorted(texts.items())
    ]


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m tarot.retrieval.index_g1")
    p.add_argument("--qdrant-path", required=True)
    p.add_argument("--variants", nargs="+", default=["c0", "c1", "c2"])
    a = p.parse_args(argv)
    docs = parsed_g1()
    qdrant = QdrantClient(path=a.qdrant_path)
    count_tokens, embed = qwen_token_counter(), qwen_embedder()
    for v in map(ChunkingVariant, a.variants):
        if qdrant.collection_exists(f"chunks_{v}"):
            require_sparse_vector(qdrant, f"chunks_{v}")
        chunks = [c for d in docs for c in chunk(d, v, count_tokens)]
        ids = [d.document.document_id for d in docs]
        new = index_chunks(qdrant, chunks, embed, {}, variant=v, document_ids=ids)
        print(f"{v}: {len(docs)} documents, {len(chunks)} chunks, {new} embedded")


if __name__ == "__main__":
    main()
