# W2-22: Delete a user's document and everything made from it

**Status:** ready-for-agent

**What to build:** A user can delete an upload at any time. Uploads are also deleted automatically after 30 days.

## Files

- Create `src/tarot/retention.py`: `delete_document`, `expire_uploads`, and a `python -m tarot.retention` command for the daily run
- Modify `src/tarot/mcp_server/server.py`: `delete_document`
- Create `tests/test_retention.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §1.5 (Privacy row) and §6.2.

## Rules

- Build deletion on request first, then the 30-day run. They share one function.
- Delete the upload, any quarantined copy, page images, database rows, index entries and every run trace for that document.
- Only documents with the source `UPLOAD` can be deleted. EDGAR filings are refused.
- A failure part way leaves the document listed as "deletion not finished", so that running it again completes it. Never report success early.
- Log only that a deletion happened, its time and its counts. Log no names, ids that contain names, or text.
- The age is counted from the upload time, in UTC.
- Cap tables and KPI sheets are stored by W2-06. Whichever of the two tickets merges second adds them to this function.
- Append the new tool names to the expected set in `test_tools_listed`. This is approved. Do not remove or weaken any assertion.

## Edge cases and failure states to test

- [ ] After deletion, searching every store and folder for the document id and for one sentence of its text finds nothing.
- [ ] A quarantined upload, which has no database row, can be deleted.
- [ ] An EDGAR id is refused and nothing changes.
- [ ] Index down: reported as not finished, and a second run completes it.
- [ ] Boundary: 30 days minus one second is kept; exactly 30 days is deleted.
- [ ] Deleting twice is not an error.
- [ ] Another document's traces are untouched.

## Dependencies

**Blocked by:**

- [W1-15](W1-15-ocr-pages.md) Read scanned pages with OCR
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
