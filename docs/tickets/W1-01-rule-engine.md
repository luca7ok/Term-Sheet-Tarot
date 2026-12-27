# W1-01: Score a liquidation preference with the restricted rule engine

**Status:** ready-for-agent

**What to build:** A validated liquidation preference gets a 0 to 100 score, the rules that fired and its benchmark deviations. The result depends only on the input and the rules file.

## Files

- Create `rules/liquidation_preference.yaml`: copy from §3.3
- Create `src/tarot/slice/__init__.py`
- Create `src/tarot/slice/rules.py`: `load_rules`, `eval_condition`, `score_clause`
- Create `tests/test_rules.py`

## Read

From `docs/arhitecture.md`, read only: §3.3 (rules and score only; the payout paragraph belongs to W1-02).

## Rules

- `eval_condition` parses with `ast.parse(mode="eval")` and walks a whitelist: `and`, `or`, `not`, comparisons, `is None`, `is not None`, attribute names, and number, string, boolean and `None` constants. It never calls `eval()`.
- The YAML conditions use lowercase `true` and `false`. Python parses these as names, so map them to booleans explicitly.
- Validate every condition when the file loads, so a bad rule fails before any clause is scored.
- An ordering comparison (`<`, `<=`, `>`, `>=`) on a null value raises an error that names the rule. It does not count as false.
- Round `(multiple - over) / step` to 9 decimals before `math.ceil`, so float error cannot add a step.
- `score_clause` refuses a clause whose status is not `ok`, or whose `multiple` or `participating` is null. Otherwise `participating == true` on a null would quietly score as non-participating.
- `worse_than_benchmark` is true only when at least one non-base rule with `pts > 0` fired. The base rule is the one whose condition is `"true"`. Negative adjustments never count. **This replaces `bool(deviations)` in the §3.3 code.**
- `deviations` stays as in §3.3: every benchmark attribute that differs, in either direction.

## Edge cases and failure states to test

- [ ] `missing_evidence`, `conflict_detected` and `needs_review` clauses each raise; no score is produced.
- [ ] Null `multiple` or null `participating` with status `ok` also raises.
- [ ] The §3.3 example scores exactly 50, with LP-BASE, LP-MULT, LP-PART and LP-CAP fired.
- [ ] `multiple` boundaries: 1.0 gives no LP-MULT; 1.01 and 1.5 give 15; 1.51 and 2.0 give 30.
- [ ] Cap boundaries: 3.0 fires LP-CAP; 3.01 and null do not.
- [ ] The total is clamped at 0 and 100.
- [ ] Rejected conditions: a function call, attribute access, subscript, lambda, arithmetic, an unknown name, `__import__('os')`.
- [ ] A rules file with an unknown key, or with neither `points` nor `points_per_step`, is rejected.
- [ ] The §3.3 example has `worse_than_benchmark=True`, and its deviations are `multiple` and `participating`.
- [ ] 1x non-participating: no deviations, not worse. 0.5x non-participating: `multiple` is a deviation, but not worse.
- [ ] 1x non-participating with cumulative dividends: worse, because LP-DIV fired, although `deviations` is empty.
- [ ] A rule that fires with 0 or negative points does not set `worse_than_benchmark`.

## Dependencies

**Blocked by:**

- [W0-04](W0-04-reading-contracts.md) Add the score, payout, fact sheet and reading contracts

**Blocks:**

- [W1-05](W1-05-card-and-template.md) Build the fact sheet, card and template paragraph
- [W2-01](W2-01-rules-anti-dilution-board.md) Extract and score anti-dilution and board composition
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
