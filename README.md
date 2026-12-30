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

## Check

```bash
bash scripts/verify.sh
```
