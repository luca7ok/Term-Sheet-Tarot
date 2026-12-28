# W1-14: Find headings without numbers

**Status:** ready-for-agent

**What to build:** Clauses are found in a term sheet whose headings have no section numbers, such as a line that says only "Liquidation Preference".

## Files

- Modify `src/tarot/ingest/parse.py`: `find_headings`
- Create `tests/test_unnumbered_headings.py`

## Read

From `docs/arhitecture.md`, read only: §5, "Chunking" bullet.

## Rules

- The new rule runs **only when the document has no numbered headings**. If the current pattern finds even one, the result is exactly what it is today.
- A heading is a line of its own that matches a known clause title from `HEADINGS` in the ontology, ignoring case and a trailing colon or full stop. A title inside a sentence is not a heading.
- Existing G1 chunks must not change. All 30 G1 filings have numbered headings today, so the new rule never runs on them.
- Do not bump `PARSER_VERSION`: that would hide stored filings until they are parsed again.

## Edge cases and failure states to test

- [ ] All 30 G1 texts give the same headings and the same chunks as before, for every chunking variant.
- [ ] A document with one numbered heading and one unnumbered title gives only the numbered one.
- [ ] The W2-15 style synthetic term sheets, which give no headings today, now give one per clause title.
- [ ] A title in the middle of a sentence is not a heading.
- [ ] A document with no titles at all still parses, with no headings.

## Dependencies

**Blocked by:** none, can start now

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
