# W0-04: Add the score, payout, fact sheet and reading contracts

**Status:** ready-for-agent

**What to build:** The rule engine, payout simulation, composer and critic share typed models, so they can be built in parallel.

## Files

- Create `src/tarot/schemas/scoring.py`: `RuleResult`, `PayoutResult`
- Create `src/tarot/schemas/reading.py`: `Card`, `FactSheet`, `Claim`, `Paragraph`, `CheckFailure`, `VerifierReport`
- Create `tests/test_reading_schema.py`

## Read

From `docs/arhitecture.md`, read only: §3.3 to §3.5.

## Rules

- `RuleResult` follows the §3.3 code: `score` (0 to 100), `fired` as `(rule_id, points)` pairs, `deviations`, `worse_than_benchmark`, `rules_version`.
- `worse_than_benchmark` and `deviations` are independent fields. `deviations` lists every difference from the benchmark, including founder-friendly ones. `worse_than_benchmark` means a non-base rule with positive points fired. **This replaces `bool(deviations)` in the §3.3 code.**
- `PayoutResult`: exit value, payout per holder class, the same under the benchmark, and the difference.
- `FactSheet` holds the only things a composer may see: the card, rule result, attributes with evidence, and payout (null when no deal numbers were given). It never holds document text.
- `FactSheet` accepts only a clause with `status=ok`.
- A `Claim` is one sentence plus exactly one source: an attribute, a rule id, a benchmark key or a payout figure. A `Paragraph` is a list of claims plus `is_fallback`.
- `CheckFailure.check` is one of the six §3.5 checks, in order: `citation`, `evidence`, `number`, `polarity`, `card`, `policy`.

## Edge cases and failure states to test

- [ ] `FactSheet` rejects each of `missing_evidence`, `conflict_detected` and `needs_review`, so none of them can reach a card.
- [ ] Score -1 and 101 are rejected; 0 and 100 are accepted.
- [ ] Deviations with `worse_than_benchmark=False` is accepted (a founder-friendly difference).
- [ ] `worse_than_benchmark=True` with no positive entry in `fired` is rejected.
- [ ] A claim with no source, or with two, is rejected.
- [ ] A `VerifierReport` that passes cannot hold failures, and one that fails must hold at least one.

## Dependencies

**Blocked by:**

- [W0-02](W0-02-clause-contracts.md) Add the extracted-clause and failure-state contracts

**Blocks:**

- [W1-01](W1-01-rule-engine.md) Score a liquidation preference with the restricted rule engine
- [W1-02](W1-02-payout-single-series.md) Simulate the payout for one preferred series

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
