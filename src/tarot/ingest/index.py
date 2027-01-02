import argparse
import hashlib
import importlib
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from qdrant_client import QdrantClient, models

from tarot.schemas import Chunk, ChunkingVariant, ComponentVersion, EdgarMetadata, sha256_hex

if sys.platform != "win32":  # Windows has no fcntl
    from fcntl import LOCK_EX, flock

Embedder = Callable[[list[str]], list[list[float]]]
MODEL = "Qwen/Qwen3-Embedding-0.6B"
EMBEDDING_MODEL = ComponentVersion(name=MODEL, version="97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3")
SPARSE_VECTOR_NAME = "bm25"
BM25_K1 = 1.2
BM25_B = 0.75
BM25_AVG_LEN = 256.0
# Part of every chunk fingerprint: bump the version when the tokenizer or weighting code changes.
BM25_SCHEME = f"bm25-v1:k1={BM25_K1}:b={BM25_B}:avg_len={BM25_AVG_LEN}"
_TOKEN_RE = re.compile(r"[^\W_]+")
SLICE = 64  # upsert every 64 chunks so a crash keeps finished work


def _token_id(token: str) -> int:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=4).digest()
    return int.from_bytes(digest, "little") & 0x7FFFFFFF


def bm25_document_vector(text: str) -> models.SparseVector:
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return models.SparseVector(indices=[], values=[])
    counts: Counter[int] = Counter(_token_id(t) for t in tokens)
    norm = BM25_K1 * (1.0 - BM25_B + BM25_B * len(tokens) / BM25_AVG_LEN)
    items = sorted(counts.items())
    return models.SparseVector(
        indices=[idx for idx, _ in items],
        values=[tf * (BM25_K1 + 1.0) / (tf + norm) for _, tf in items],
    )


def bm25_query_vector(text: str) -> models.SparseVector:
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return models.SparseVector(indices=[], values=[])
    indices = sorted({_token_id(t) for t in tokens})
    return models.SparseVector(indices=indices, values=[1.0] * len(indices))


def has_sparse_vector(client: QdrantClient, collection: str) -> bool:
    sparse = client.get_collection(collection).config.params.sparse_vectors
    return bool(sparse and SPARSE_VECTOR_NAME in sparse)


def reindex_needed(collection: str) -> str:
    variant = collection.removeprefix("chunks_")
    return (
        f"{collection}: collection has no {SPARSE_VECTOR_NAME!r} sparse vector; re-index needed, "
        f"run: python -m tarot.ingest.index --variants {variant} "
        "(--qdrant-url URL | --qdrant-path PATH)"
    )


def require_sparse_vector(client: QdrantClient, collection: str) -> None:
    """Refuse a collection where any point lacks BM25, as after an interrupted rebuild."""
    missing = models.Filter(must_not=[models.HasVectorCondition(has_vector=SPARSE_VECTOR_NAME)])
    if (
        not has_sparse_vector(client, collection)
        or client.count(collection, count_filter=missing, exact=True).count
    ):
        raise ValueError(reindex_needed(collection))


def qwen_embedder(batch_size: int = 16, allow_cpu: bool = False) -> Embedder:
    torch = importlib.import_module("torch")
    SentenceTransformer = importlib.import_module("sentence_transformers").SentenceTransformer

    if torch.backends.mps.is_available():
        device = "mps"
    elif torch.cuda.is_available():
        device = "cuda"
    elif allow_cpu:
        device = "cpu"
    else:
        raise RuntimeError("no MPS or CUDA device, CPU is ~30x slower, pass allow_cpu=True")
    model = SentenceTransformer(MODEL, device=device, revision=EMBEDDING_MODEL.version)
    return lambda texts: model.encode(
        texts, batch_size=batch_size, normalize_embeddings=True
    ).tolist()


def _existing(client: QdrantClient, name: str, documents: set[str]) -> dict[str, str | None]:
    if not client.collection_exists(name):
        return {}
    scope = models.Filter(
        must=[
            models.FieldCondition(key="document_id", match=models.MatchAny(any=sorted(documents)))
        ]
    )
    have = {}
    offset = None
    while True:
        points, offset = client.scroll(
            name, scope, offset=offset, limit=256, with_payload=["embedding_fingerprint"]
        )
        have.update({str(p.id): (p.payload or {}).get("embedding_fingerprint") for p in points})
        if offset is None:
            return have


@contextmanager
def _collection_write_lock(name: str) -> Iterator[None]:
    lock_dir = Path(
        os.environ.get("TAROT_INDEX_LOCK_DIR", Path.home() / ".cache/tarot/index-locks")
    )
    lock_dir.mkdir(parents=True, exist_ok=True)
    # Keep the file in place so a waiter and a new writer always lock the same inode.
    with (lock_dir / f"{name}.lock").open("a") as lock_file:
        if sys.platform != "win32":  # shortcut: no lock on Windows, run one writer at a time there
            flock(lock_file, LOCK_EX)
        yield


def _fingerprint(model: ComponentVersion, body: str) -> str:
    return sha256_hex(json.dumps([model.name, model.version, BM25_SCHEME, body]))


def _vectors(dense: list[float], body: str, *, sparse: bool) -> dict:
    extra = {SPARSE_VECTOR_NAME: bm25_document_vector(body)} if sparse else {}
    return {"dense": dense, **extra}


def index_chunks(
    client: QdrantClient,
    chunks: list[Chunk],
    embed: Embedder,
    edgar: dict[str, EdgarMetadata],
    *,
    variant: ChunkingVariant | None = None,
    document_ids: Iterable[str] = (),
    embedding_model: ComponentVersion | None = None,
) -> int:
    """Index a complete chunk set for each supplied document, in one variant.

    Pass document_ids and variant to also reconcile documents that produced no chunks.
    All processes writing to the collection must share the same TAROT_INDEX_LOCK_DIR.
    """
    if chunks and variant is None:
        variant = chunks[0].variant
    documents = set(document_ids) | {c.document_id for c in chunks}
    if not documents:
        return 0
    if variant is None or any(c.variant != variant for c in chunks):
        raise ValueError("index_chunks requires one chunking variant")
    name = f"chunks_{variant}"
    model = EMBEDDING_MODEL if embedding_model is None else embedding_model
    with _collection_write_lock(name):
        return _index_locked(client, name, documents, chunks, embed, edgar, model)


def _index_locked(
    client: QdrantClient,
    name: str,
    documents: set[str],
    chunks: list[Chunk],
    embed: Embedder,
    edgar: dict[str, EdgarMetadata],
    model: ComponentVersion,
) -> int:
    have = _existing(client, name, documents)
    new = []
    current_ids = set()
    for c in chunks:
        point_id = str(c.chunk_id)
        current_ids.add(point_id)
        body = f"{c.header}\n\n{c.text}" if c.header else c.text
        fingerprint = _fingerprint(model, body)
        if have.get(point_id) != fingerprint:
            new.append((c, body, fingerprint))
    # A collection from before BM25 stays dense-only until rebuild_collection is run on it.
    sparse = not client.collection_exists(name) or has_sparse_vector(client, name)
    for i in range(0, len(new), SLICE):
        batch = new[i : i + SLICE]
        vectors = embed([body for _, body, _ in batch])
        if not client.collection_exists(name):
            client.create_collection(
                name,
                vectors_config={
                    "dense": models.VectorParams(
                        size=len(vectors[0]), distance=models.Distance.COSINE
                    )
                },
                sparse_vectors_config={
                    SPARSE_VECTOR_NAME: models.SparseVectorParams(modifier=models.Modifier.IDF)
                },
            )
            client.create_payload_index(name, "document_id", models.PayloadSchemaType.KEYWORD)
        result = client.upsert(
            name,
            [
                models.PointStruct(
                    id=str(c.chunk_id),
                    vector=_vectors(v, body, sparse=sparse),
                    payload={
                        "document_id": c.document_id,
                        "variant": str(c.variant),
                        "section_path": list(c.section_path),
                        "span_start": c.span.start,
                        "span_end": c.span.end,
                        "content_hash": c.content_hash,
                        "text": c.text,
                        "header": c.header,
                        "embedding_fingerprint": fingerprint,
                        **(
                            edgar[c.document_id].model_dump(mode="json")
                            if c.document_id in edgar
                            else {}
                        ),
                    },
                )
                for (c, body, fingerprint), v in zip(batch, vectors, strict=True)
            ],
            wait=True,
        )
        if result.status != models.UpdateStatus.COMPLETED:
            raise RuntimeError(f"{name}: replacement upsert did not complete ({result.status})")

    # Keep old points until every replacement batch has been written successfully.
    obsolete = sorted(have.keys() - current_ids)
    for i in range(0, len(obsolete), SLICE):
        result = client.delete(
            name, models.PointIdsList(points=[*obsolete[i : i + SLICE]]), wait=True
        )
        if result.status != models.UpdateStatus.COMPLETED:
            raise RuntimeError(
                f"{name}: obsolete point deletion did not complete ({result.status})"
            )
    return len(new)


def rebuild_collection(client: QdrantClient, variant: ChunkingVariant, embed: Embedder) -> int:
    """Re-embed every stored point with dense and BM25 vectors, in place.

    Nothing is deleted and the text comes from the payload, so uploads survive.
    If it stops part way, hybrid search keeps refusing the collection: run it again.
    """
    name = f"chunks_{variant}"
    with _collection_write_lock(name):
        if not has_sparse_vector(client, name):
            client.create_vector_name(
                name,
                SPARSE_VECTOR_NAME,
                models.SparseVectorNameConfig(
                    sparse=models.SparseVectorConfig(modifier=models.Modifier.IDF)
                ),
            )
        count, offset = 0, None
        while True:
            points, offset = client.scroll(name, offset=offset, limit=SLICE, with_payload=True)
            payloads = [p.payload or {} for p in points]
            bodies = [
                f"{p['header']}\n\n{p['text']}" if p.get("header") else p["text"] for p in payloads
            ]
            if points:
                result = client.upsert(
                    name,
                    [
                        models.PointStruct(
                            id=point.id,
                            vector=_vectors(v, body, sparse=True),
                            payload={
                                **payload,
                                "embedding_fingerprint": _fingerprint(EMBEDDING_MODEL, body),
                            },
                        )
                        for point, payload, body, v in zip(
                            points, payloads, bodies, embed(bodies), strict=True
                        )
                    ],
                    wait=True,
                )
                if result.status != models.UpdateStatus.COMPLETED:
                    raise RuntimeError(f"{name}: rebuild upsert did not complete ({result.status})")
                count += len(points)
            if offset is None:
                return count


def main(argv: list[str] | None = None, *, embed: Embedder | None = None) -> None:
    p = argparse.ArgumentParser(
        prog="python -m tarot.ingest.index",
        description="Rebuild existing collections so that they support hybrid search.",
    )
    p.add_argument("--variants", nargs="+", type=ChunkingVariant, required=True)
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--qdrant-url")
    where.add_argument("--qdrant-path")
    p.add_argument("--allow-cpu", action="store_true")
    a = p.parse_args(argv)
    client = QdrantClient(path=a.qdrant_path) if a.qdrant_path else QdrantClient(a.qdrant_url)
    try:
        if missing := [v for v in a.variants if not client.collection_exists(f"chunks_{v}")]:
            raise SystemExit(f"no chunks_{missing[0]} collection to rebuild")
        embed = embed or qwen_embedder(allow_cpu=a.allow_cpu)
        for v in a.variants:
            print(f"{v}: rebuilt {rebuild_collection(client, v, embed)} points")
    finally:
        client.close()


if __name__ == "__main__":
    main()
