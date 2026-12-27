# W2-05: Draw the three-card spread

**Status:** ready-for-agent

**What to build:** Scores, ontology patterns and the forecast become one Economics, one Control and one Future card. The same inputs always give the same spread.

## Files

- Create `src/tarot/slice/spread.py`: `draw_spread`
- Modify `src/tarot/schemas/reading.py`: add `Spread`
- Modify `src/tarot/mcp_server/server.py`
- Create `tests/test_spread.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §1.1 and §2.1 (table and dotted-arrow note).

## Rules

- Get every card from `card_for` in `src/tarot/slice/cards.py` (W1-05). Do not define a second mapping or read `rules/card_mapping.yaml` here.
- Clauses by domain: Economics has liquidation preference and anti-dilution; Control has board, drag-along and protective provisions. Each position uses its highest-scoring clause, and ties go to the order above.
- Future score: 100 times the chance that the clause bites (W2-09), rounded to a whole number. It has no benchmark, so pass `worse_than_benchmark=False`; only the score of 40 can reverse it.
- Matched patterns are listed on the spread. They do not change the score.
- No randomness and no model call.
- Append the new tool names to the expected set in `test_tools_listed`. This is approved. Do not remove or weaken any assertion.

## Edge cases and failure states to test

- [ ] `missing_evidence`: a position with no scored clause is marked "Insufficient data" and has no card.
- [ ] `conflict_detected` and `needs_review` clauses are never chosen for a card.
- [ ] No KPI sheet, or KPI history under 12 months: the Future card says it is market-only.
- [ ] No forecast at all: the Future position is "Insufficient data".
- [ ] Ties resolve in the documented order, and input order does not change the spread.
- [ ] For every score from 0 to 100, each position's card equals the `card_for` result.

## Dependencies

**Blocked by:**

- [W1-05](W1-05-card-and-template.md) Build the fact sheet, card and template paragraph
- [W2-02](W2-02-rules-drag-protective.md) Extract and score drag-along and protective provisions
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces
- [W2-09](W2-09-payout-cap-table.md) Simulate payouts with a cap table and exit uncertainty

**Blocks:**

- [W2-12](W2-12-mcp-reading-tools.md) Compose and verify the full reading over MCP

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
