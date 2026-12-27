# W1-02: Simulate the payout for one preferred series

**Status:** ready-for-agent

**What to build:** Given an exit value and one series' terms, code computes what the series and common receive, next to the 1x non-participating benchmark.

## Files

- Create `src/tarot/simulation/__init__.py`
- Create `src/tarot/simulation/payout.py`: `simulate_payout`
- Create `tests/test_payout.py`

## Read

From `docs/arhitecture.md`, read only: §3.3, "Payout simulation" paragraph only.

## Rules

- Non-participating: the holder takes the larger of the preference and converting to common.
- Participating: preference first, then a pro rata share of the rest. A cap limits the **total**. The holder converts when that pays more than the cap.
- Compute in `Decimal` or whole cents, not floats. Payouts must add up to the exit value exactly.
- One series only. Cap tables, stacked preferences and Monte Carlo are W2-09.

## Edge cases and failure states to test

- [ ] Clauses with any status other than `ok`, or with null `multiple` or `participating`, raise.
- [ ] The §3.3 example: $10M exit, $4M invested, 20% as-converted, 1.5x participating with a 3x cap gives $6.8M and $3.2M. The benchmark gives $4.0M and $6.0M.
- [ ] Same terms, exact turning points: a $6M exit goes entirely to Series A; $36M is where the cap is reached ($12M); $60M is where converting equals the cap ($12M); $70M converts ($14M).
- [ ] Exit of 0 gives zeros. A negative exit, a negative investment, or ownership outside 0 to 1 raises.
- [ ] For a grid of exits, payouts sum to the exit value and are never negative.

## Dependencies

**Blocked by:**

- [W0-04](W0-04-reading-contracts.md) Add the score, payout, fact sheet and reading contracts

**Blocks:**

- [W1-05](W1-05-card-and-template.md) Build the fact sheet, card and template paragraph
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces
- [W2-09](W2-09-payout-cap-table.md) Simulate payouts with a cap table and exit uncertainty

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
