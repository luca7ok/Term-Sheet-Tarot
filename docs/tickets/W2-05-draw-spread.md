# W2-05: Draw the three-card spread

**Status:** ready-for-agent

**What to build:** Scores, ontology patterns and the forecast become one Economics, one Control and one Future card. The same inputs always give the same spread.

## Files

- Create `src/tarot/slice/spread.py`: `draw_spread`
- Create `rules/future_card.yaml`: the constants below, version `0.1-draft`
- Modify `src/tarot/schemas/reading.py`: add `Spread`
- Modify `src/tarot/mcp_server/server.py`
- Create `tests/test_spread.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §1.1, §2.1 (table and dotted-arrow note) and §3.7.

## Rules

- Get every card from `card_for` in `src/tarot/slice/cards.py` (W1-05). Do not define a second mapping or read `rules/card_mapping.yaml` here.
- Clauses by domain: Economics has liquidation preference and anti-dilution; Control has board, drag-along and protective provisions. Each position uses its highest-scoring clause, and ties go to the order above.
- Future card: how hard the funding market looks. It does not depend on the payout.
  - Market score: the percentage of past quarters whose `down_round_share` was strictly below the forecast.
  - "The forecast" is the mean of the medians for the next 4 quarters.
  - Runway score, only with 12 or more months of KPIs: `100 * max(0, 1 - months / 24)`. "Beyond the horizon" of a 24-month forecast scores 0.
  - Card score: the market score, or the plain mean of the two, rounded half up.
  - It has no benchmark, so pass `worse_than_benchmark=False`; only the score of 40 can reverse it.
- Runway months are an optional input. This ticket does not need W2-08; test with fixed values.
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
- [ ] Exact Future scores: forecast above 15 of 20 past quarters is 75; with 12 months of runway it is 63 (62.5 rounded half up); with 24 months it is 38 (37.5 rounded half up).
- [ ] Runway of 0 months scores 100, and of 30 months scores 0.
- [ ] A past quarter equal to the forecast is not counted as below it.

## Dependencies

**Blocked by:**

- [W1-05](W1-05-card-and-template.md) Build the fact sheet, card and template paragraph
- [W2-02](W2-02-rules-drag-protective.md) Extract and score drag-along and protective provisions
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces
- [W2-07](W2-07-forecast-market.md) Forecast a market series with Timestral

**Blocks:**

- [W2-12](W2-12-mcp-reading-tools.md) Compose and verify the full reading over MCP

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
