# Term Sheet Tarot

Turns a venture term sheet into a grounded risk table. It is an educational risk summary, not
legal advice.

## Run the web page

The API needs the same services as `python -m tarot.slice`: Qdrant and the self-hosted models.

```bash
uv sync --extra embed --extra documents
uv run python -m tarot.api        # API on http://127.0.0.1:8010
```

In a second terminal (Node 22.22.2+ on 22.x, 24.15.0+ on 24.x, or 26+):

```bash
cd web
npm ci
npm run dev                       # page on http://127.0.0.1:3000
```

**There are no accounts in this release.** Anyone who can reach the API can upload, so both the API
and the page bind to `127.0.0.1` only. Do not expose them to a network.

After a change to the API or to a model it returns, run `npm run types` in `web/` and commit
`web/features/upload/api-types.ts`.

## Rebuild a search index

A Qdrant collection built before hybrid search has no `bm25` vector. Dense search and ingestion
keep working on it; `hybrid` and `hybrid_rerank` fail with "re-index needed". Rebuild it once,
with the API and ingestion stopped:

```bash
uv run python -m tarot.ingest.index --variants c2 --qdrant-url http://localhost:6333
```

Use `--qdrant-path` for an on-disk index. The command re-embeds every stored chunk in place and
deletes nothing. If it stops part way, run it again.

## Check

```bash
bash scripts/verify.sh
```
