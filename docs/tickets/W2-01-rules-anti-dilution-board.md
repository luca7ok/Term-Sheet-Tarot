# W2-01: Extract and score anti-dilution and board composition

**Status:** ready-for-agent

**What to build:** The slice handles two more clause types with the same extraction, evidence and scoring path.

## Files

- Create `rules/anti_dilution.yaml` and `rules/board_composition.yaml`
- Modify `src/tarot/schemas/extraction.py`: add both attribute models, their union, and `to_gold`
- Modify `src/tarot/slice/extract.py` and `src/tarot/slice/locate.py`: choose schema and headings by clause type
- Modify `src/tarot/slice/rules.py`: load rules by clause type and required attributes per type
- Create `tests/test_rules_control.py`

## Read

From `docs/arhitecture.md`, read only: §3.6 (extension order). Use `src/tarot/ontology/clauses.py` for the attributes and benchmark.

## Rules

- Use `version: "0.1-draft"` and put this comment at the top of each file: `# Draft weights, to be calibrated in E8 (Week 12).` Do not wait for final weights.
- `anti_dilution` points: base 20; `method == 'narrow_based_weighted_average'` +15; `method == 'full_ratchet'` +25; `method == 'none'` -10; `pay_to_play == true` -5.
- `board_composition` points: base 20; `investor_majority == true` +25; `independent_seats == 0` +10; `common_seats > investor_seats` -10.
- Take each benchmark from `BENCHMARK` in the ontology.
- Keep the attribute names from the ontology: `method`, `pay_to_play`; `investor_seats`, `common_seats`, `independent_seats`. All are nullable here.
- `investor_majority` is a named derived value computed in Python: investor seats outnumber all other seats. It is null if any seat count is null. Do not add arithmetic to the evaluator.
- Set `worse_than_benchmark` and `deviations` with the W1-01 code. Do not add a second definition.
- Add these attributes to the quote check from W1-12.

## Edge cases and failure states to test

- [ ] For each type, `missing_evidence`, `conflict_detected` and `needs_review` all give no score.
- [ ] A null `pay_to_play` is not treated as `False`. A null seat count is not treated as 0.
- [ ] Each benchmark clause has no deviations and is not worse than the benchmark.
- [ ] Exact scores: broad-based without pay-to-play is 20; full ratchet is 45; full ratchet with pay-to-play is 40; no protection with pay-to-play is 5.
- [ ] Exact scores for investor/common/independent seats: 2/2/1 is 20; 3/2/1 is 20; 4/2/1 is 45; 2/1/0 is 55; 1/2/0 is 20.
- [ ] Both files load with version `0.1-draft`, and `RuleResult` records it.
- [ ] All liquidation preference tests still pass unchanged.
- [ ] Founder-friendly differences are listed in `deviations` but are not worse: broad-based with pay-to-play (15), and a 1/2/1 board (10).
- [ ] Worse: narrow-based (35), full ratchet with pay-to-play (40), and a 1/2/0 board (20, because the missing independent seat adds points).
- [ ] A 3/2/1 board (20) has a deviation but is not worse.
- [ ] A quote that contradicts its value, such as "broad-based" with `full_ratchet`, or "two directors" with 3, is `needs_review`.

## Dependencies

**Blocked by:**

- [W1-01](W1-01-rule-engine.md) Score a liquidation preference with the restricted rule engine
- [W1-04](W1-04-locate-and-merge.md) Handle a missing clause and conflicting clauses
- [W1-12](W1-12-quote-supports-value.md) Check that a quote supports its value
- [W1-13](W1-13-conflict-rules.md) Fix the unnamed-series and seniority conflict rules

**Blocks:**

- [W2-02](W2-02-rules-drag-protective.md) Extract and score drag-along and protective provisions

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
