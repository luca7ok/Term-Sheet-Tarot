import argparse
import csv
import os
import time
from pathlib import Path

from qdrant_client import QdrantClient, models

from tarot.ingest.chunk import chunk, qwen_token_counter
from tarot.ingest.index import EMBEDDING_MODEL, index_chunks, qwen_embedder
from tarot.ingest.parse import DB_PATH, PARSER_VERSION, ParsedDocument, Store, load_or_parse
from tarot.policy import Policy, PolicyError, check_policy
from tarot.schemas import ChunkingVariant, ComponentVersion, DocumentSource, EdgarMetadata, Manifest

MANIFEST_DIR = Path("data/manifests")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m tarot.ingest")
    p.add_argument("raw_dir", type=Path)
    p.add_argument("--variants", nargs="+", default=["c0", "c1", "c2"])
    where = p.add_mutually_exclusive_group()
    where.add_argument("--qdrant-url", default="http://localhost:6333")
    where.add_argument("--qdrant-path")
    p.add_argument("--db", type=Path, default=DB_PATH)
    p.add_argument("--limit", type=int)
    p.add_argument("--allow-cpu", action="store_true")
    args = p.parse_args(argv)

    with (args.raw_dir / "index.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))[: args.limit]
    if not rows:
        raise SystemExit(f"{args.raw_dir / 'index.csv'}: no filings to ingest")
    edgar = {
        r["document_id"]: EdgarMetadata.model_validate(
            {k: r[k] for k in EdgarMetadata.model_fields}
        )
        for r in rows
    }
    store = Store(args.db)
    docs, flagged = [], []
    try:
        for r in rows:
            i = r["document_id"]
            parsed, cached = load_or_parse(
                store,
                args.raw_dir / r["path"],
                i,
                DocumentSource.EDGAR,
                edgar[i],
                kind=r.get("kind") or None,
            )
            # a cached filing may have been stored before filings were screened
            screened = check_policy(parsed.text, Policy.prompt_injection)
            if screened.flagged:
                del edgar[i]  # index_chunks deletes the chunks of any ID it is given without chunks
                stored = store.has_content(i, parsed.document.content_hash)
                flagged.append(
                    f"flagged: {i} policy={screened.policy} score={screened.score}"
                    f" threshold={screened.threshold}{' already stored' if stored else ''}"
                )
                continue
            if not cached:
                store.put(parsed)
            docs.append(parsed)
        if docs:
            _index(args, docs, edgar)
    except PolicyError as error:
        raise SystemExit(f"Policy service unavailable: {error}") from error
    finally:
        for line in flagged:
            print(line)


def _index(
    args: argparse.Namespace, docs: list[ParsedDocument], edgar: dict[str, EdgarMetadata]
) -> None:
    client = (
        QdrantClient(path=args.qdrant_path) if args.qdrant_path else QdrantClient(args.qdrant_url)
    )
    count_tokens, embed = qwen_token_counter(), qwen_embedder(allow_cpu=args.allow_cpu)
    for v in args.variants:
        start = time.monotonic()
        variant = ChunkingVariant(v)
        chunks = [c for d in docs for c in chunk(d, variant, count_tokens)]
        new = index_chunks(client, chunks, embed, edgar, variant=variant, document_ids=edgar)
        in_index = client.count(
            f"chunks_{variant}",
            models.Filter(
                must=models.FieldCondition(
                    key="document_id", match=models.MatchAny(any=list(edgar))
                )
            ),
            exact=True,
        ).count
        manifest = Manifest.create(
            parser=ComponentVersion(name="stdlib-regex", version=PARSER_VERSION),
            embedding_model=EMBEDDING_MODEL,
            chunking_variant=variant,
            document_ids=list(edgar),
            chunk_count=in_index,
        )
        MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
        path = MANIFEST_DIR / f"{manifest.snapshot_id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(manifest.model_dump_json(indent=2))
        os.replace(tmp, path)
        print(
            f"{variant}: new_embeddings={new} total_chunks={in_index} manifest={path}"
            f" elapsed={time.monotonic() - start:.1f}s"
        )


if __name__ == "__main__":
    main()
