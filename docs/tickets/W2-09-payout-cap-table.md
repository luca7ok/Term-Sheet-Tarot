# W2-09: Simulate payouts with a cap table

**Status:** ready-for-agent

**What to build:** With a cap table, each holder's payout is shown in money, with stacked preferences. It is shown for the exit value the user chooses, beside the payout under the benchmark terms.

## Files

- Create `src/tarot/simulation/waterfall.py`
- Modify `src/tarot/simulation/payout.py`: call the waterfall for a single series too
- Modify `src/tarot/schemas/scoring.py`: add payout per holder
- Modify `src/tarot/mcp_server/server.py`
- Create `tests/test_waterfall.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §1.2 (Cap table row), §3.3 ("Payout simulation" and the paragraph after it), and the Conflicting Evidence row of the §2.2 table.

## Rules

- Pay preferences by `seniority_rank`. Equal ranks share in proportion to what they are owed.
- Each series chooses whether to convert. Solve for a stable set of choices, because one series' choice affects the others.
- The user sets the exit value. Do not take it from a forecast or a valuation, and show no probability.
- Also return the payout under the benchmark terms, so the two can be compared.
- There is no randomness.
- If the cap table and term sheet disagree, for example on share count, return `conflict_detected` with both values. Do not pick one. A pair's source can then be a spreadsheet cell, so extend the conflict model; the user settles it with `confirm_value` (W2-20).
- This ticket is on the cut list. The reading and the exit slider work without it.

## Edge cases and failure states to test

- [ ] `conflict_detected`: a mismatch in share count or multiple returns both values and no payout.
- [ ] Every W1-02 case gives the same result through the waterfall.
- [ ] Payouts sum to the exit value exactly for two and three series, across a grid of exits.
- [ ] Equal ranks with too little money share in proportion. Different ranks pay the senior series first.
- [ ] A clause with benchmark terms gives two equal payouts.
- [ ] No exit value: an error that asks for it, not a default.

## Dependencies

**Blocked by:**

- [W1-02](W1-02-payout-single-series.md) Simulate the payout for one preferred series
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces
- [W2-06](W2-06-load-company-data.md) Load a cap table or KPI sheet with exact errors
- [W2-20](W2-20-confirm-value.md) Let the user confirm or correct a value

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
