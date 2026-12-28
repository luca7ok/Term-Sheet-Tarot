# W1-08: Stop uploads from overwriting other documents

**Status:** ready-for-agent

**What to build:** A user upload can no longer replace an EDGAR filing by passing its `document_id`.

## Files

- Modify `src/tarot/mcp_server/server.py`: `ingest_document`
- Modify `.gitignore`: add `data/uploads/`
- Modify `tests/test_mcp_server.py`: add tests; keep the existing assertions

## Read

From `docs/arhitecture.md`, read only: §1.4, "Design rules for ingestion" only.

## Rules

- If the stored document with that id has a source other than `UPLOAD`, raise and name the id.
- Replacing an earlier upload under the same id still works: the tool documents this.
- The check runs before parsing, storing or indexing.
- The `edgar-` prefix is reserved for the crawler. Refuse an upload whose requested id starts with it, ignoring case, even if no such document is stored yet.

## Edge cases and failure states to test

- [ ] Uploading with the id of a stored EDGAR document is an error, and that document's stored text and chunks are unchanged.
- [ ] Re-uploading changed content under an upload id replaces its chunks.
- [ ] A stored document whose parser version is out of date is still protected. `Store.get` hides such rows, so it is not enough on its own.
- [ ] No other §2.2 state applies.
- [ ] Uploading with the unused id `edgar-new` is refused, and so is `EDGAR-new`.
- [ ] `git check-ignore data/uploads/x.pdf` and `git check-ignore data/uploads/quarantine/x.pdf` both succeed.

## Dependencies

**Blocked by:**

- [W0-01](W0-01-toolchain.md) Add mypy to the gates and add the project dependencies

**Blocks:**

- [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces
- [W2-06](W2-06-load-company-data.md) Load a cap table or KPI sheet with exact errors

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
