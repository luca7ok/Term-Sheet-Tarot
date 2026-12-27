# W2-09: Simulate payouts with a cap table and exit uncertainty

**Status:** ready-for-agent

**What to build:** With a cap table, each holder's payout is shown in money, with stacked preferences. With a market forecast, the result adds the chance that the clause leaves common worse off than the benchmark.

## Files

- Create `src/tarot/simulation/waterfall.py`
- Modify `src/tarot/simulation/payout.py`: call the waterfall for a single series too
- Modify `src/tarot/schemas/scoring.py`: add payout per holder and bite probability
- Modify `src/tarot/mcp_server/server.py`
- Create `tests/test_waterfall.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §1.2 (Cap table row), and the Conflicting Evidence row of the §2.2 table.

## Rules

- Pay preferences by `seniority_rank`. Equal ranks share in proportion to what they are owed.
- Each series chooses whether to convert. Solve for a stable set of choices, because one series' choice affects the others.
- "Bites" means common receives less than under the benchmark terms.
- Assumption to confirm in review: exit values are drawn from the market valuation quantiles by linear interpolation. The spec does not define this.
- Use a fixed, recorded random seed. Runway does not change the payout; it is shown next to it.
- If the cap table and term sheet disagree, for example on share count, return `conflict_detected` with both values. Do not pick one.
- Exit values come from the `median_pre_money_series_a` series. Test with the W2-07 fixture; do not wait for the real figures.

## Edge cases and failure states to test

- [ ] `conflict_detected`: a mismatch in share count or multiple returns both values and no payout.
- [ ] Every W1-02 case gives the same result through the waterfall.
- [ ] Payouts sum to the exit value exactly for two and three series, across a grid of exits.
- [ ] Equal ranks with too little money share in proportion. Different ranks pay the senior series first.
- [ ] Benchmark terms give a bite probability of exactly 0.
- [ ] The same seed gives the same result.
- [ ] No forecast: payouts are returned without a probability.

## Dependencies

**Blocked by:**

- [W1-02](W1-02-payout-single-series.md) Simulate the payout for one preferred series
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces
- [W2-06](W2-06-load-company-data.md) Load a cap table or KPI sheet with exact errors
- [W2-07](W2-07-forecast-market.md) Forecast a market series with Timestral

**Blocks:**

- [W2-05](W2-05-draw-spread.md) Draw the three-card spread

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
