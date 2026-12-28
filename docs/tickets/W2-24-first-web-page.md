# W2-24: Show an upload and its risk table on a web page

**Status:** ready-for-agent

**What to build:** A user opens a web page, uploads a term sheet, watches the real steps complete, and sees the risk table.

## Files

- Create `src/tarot/api/`: a thin FastAPI app
- Create `web/`: a Next.js and TypeScript app
- Modify `pyproject.toml` and `uv.lock`: add `fastapi`, `uvicorn` and `python-multipart`
- Modify `scripts/verify.sh`: lint, type check and build `web/`
- Modify `.gitignore`: `web/node_modules/` and `web/.next/`
- Create `tests/test_api.py`

## Read

From `docs/arhitecture.md`, read only: §1.1, §2.1 (diagram) and the User-Visible Output column of the §2.2 table.

## Rules

- The API validates input, calls existing functions and returns the shared models. It holds no scoring or extraction logic.
- Progress comes from the run trace, so the page shows only steps that really ran.
- Upload names are never used as paths. Limit the file size and accept only the suffixes the ingestion accepts.
- Bind to `127.0.0.1`. There are no accounts in this release; say so in the README.
- Show document text as text, never as HTML.
- Plain and readable is enough here. W2-25 and W2-27 bring the design.
- Generate the TypeScript types from the API schema instead of writing them by hand.

## Edge cases and failure states to test

- [ ] Each status shows its §2.2 output: `ok`, `missing_evidence`, `conflict_detected` with both quotes, `needs_review`.
- [ ] A quarantined upload shows the reason and no table.
- [ ] Rejected with a clear message: too large, wrong type, empty.
- [ ] A file named `../../x.pdf` is stored safely inside the upload folder.
- [ ] Text containing `<script>` is displayed, not run.
- [ ] A model service that is down gives an error on the page, not an endless progress bar.
- [ ] The page works with the keyboard only.

## Dependencies

**Blocked by:**

- [W1-07](W1-07-slice-cli.md) Run the liquidation preference slice end to end
- [W1-10](W1-10-pdf-docx.md) Ingest digital PDF and DOCX files

**Blocks:**

- [W2-27](W2-27-reading-page.md) Show the three cards and open the quote behind each claim
- [W2-28](W2-28-confirm-page.md) Ask the user for missing and doubtful values on one page
- [W2-29](W2-29-exit-slider.md) Change the exit value and watch the payout
- [W2-30](W2-30-follow-up-page.md) Ask follow-up questions on the page

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
