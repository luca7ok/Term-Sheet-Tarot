# W1-04: Handle a missing clause and conflicting clauses

**Status:** done

**What to build:** For a whole document, the slice finds the liquidation preference, tries one fallback lookup if it is not found, and reports a conflict instead of choosing between two values.

## Files

- Create `src/tarot/slice/locate.py`: `extract_document`
- Create `tests/test_locate.py`

## Read

From `docs/arhitecture.md`, read only: §2.2, Missing Evidence and Conflicting Evidence rows.

## Rules

- First pass: chunks whose section path matches `HEADINGS[liquidation_preference]`.
- If that finds nothing, run exactly one fallback through the existing `tarot.retrieval.search.search`. If there is still nothing, return `missing_evidence`.
- Group extractions by series. Within one series, different non-null values for one attribute give `conflict_detected` with every `(value, span)` pair, and the attribute becomes null.
- Different values for **different** series are normal and are not a conflict.
- A null next to a value is not a conflict; keep the value and its evidence.

## Edge cases and failure states to test

- [ ] `missing_evidence`: a document without the clause makes exactly one fallback search and gives no attributes.
- [ ] The fallback finds the clause: the result is `ok`.
- [ ] `conflict_detected`: 1x and 1.5x for Series A in two sections gives both values with both exact spans.
- [ ] Series A at 1x and Series B at 2x gives two `ok` clauses.
- [ ] Equal values in two spans give `ok`.
- [ ] `needs_review` from one span is not hidden by an `ok` span of the same series.

## Dependencies

**Blocked by:**

- [W1-03](W1-03-extract-one-span.md) Extract a liquidation preference from one span with checked evidence

**Blocks:**

- [W1-07](W1-07-slice-cli.md) Run the liquidation preference slice end to end
- [W1-13](W1-13-conflict-rules.md) Fix the unnamed-series and seniority conflict rules
- [W2-01](W2-01-rules-anti-dilution-board.md) Extract and score anti-dilution and board composition

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
