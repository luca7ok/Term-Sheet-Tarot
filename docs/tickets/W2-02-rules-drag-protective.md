# W2-02: Extract and score drag-along and protective provisions

**Status:** ready-for-agent

**What to build:** All five clause types that have gold labels can be extracted and scored.

## Files

- Create `rules/drag_along.yaml` and `rules/protective_provisions.yaml`
- Modify `src/tarot/schemas/extraction.py`
- Modify `src/tarot/slice/rules.py`: add an `in` comparison for set attributes
- Modify `tests/test_rules_control.py`

## Read

From `docs/arhitecture.md`, read only: §3.6 (extension order). Use `src/tarot/ontology/clauses.py` for the attributes and benchmark.

## Rules

- Use `version: "0.1-draft"` and put this comment at the top of each file: `# Draft weights, to be calibrated in E8 (Week 12).` Do not wait for final weights.
- `drag_along` points: base 20; `'common_majority' not in trigger_holders` +20; `'board' not in trigger_holders` +10; `founder_carve_outs == true` -10.
- `protective_provisions` points: base 20; `voting_threshold == 'supermajority'` +10; `'liquidation_or_sale' not in veto_matters` -10; `'debt_above_threshold' not in veto_matters` -5.
- Take each benchmark from `BENCHMARK` in the ontology.
- `in` and `not in` accept only a constant on the left and an attribute on the right.
- Pay-to-play as its own clause and founder vesting are not covered: they have no schema and no gold labels.
- Set `worse_than_benchmark` and `deviations` with the W1-01 code. Do not add a second definition.
- Add these attributes to the quote check from W1-12.

## Edge cases and failure states to test

- [ ] `missing_evidence`, `conflict_detected` and `needs_review` give no score for either type.
- [ ] Two spans listing the same veto matters in a different order are not a conflict. Different sets are.
- [ ] An empty set is different from null: null is refused, and an empty set is scored for protective provisions and rejected for drag-along.
- [ ] `in` on a null attribute raises.
- [ ] Evaluator rejection tests from W1-01 still pass.
- [ ] Exact drag-along scores: all three holders without carve-outs is 20; preferred only is 50; preferred only with carve-outs is 40.
- [ ] Exact protective provisions scores: all seven matters with a majority is 20; the same with a supermajority is 30; an empty set with a majority is 5.
- [ ] Both files load with version `0.1-draft`.
- [ ] Each benchmark clause has no deviations and is not worse than the benchmark.
- [ ] Founder-friendly differences are listed in `deviations` but are not worse: all three holders with carve-outs (10), and an empty veto set with a majority (5).
- [ ] Worse: preferred-only drag-along with carve-outs (40), and a supermajority with all seven matters (30).
- [ ] A veto matter or trigger holder that its quote does not name is `needs_review`.

## Dependencies

**Blocked by:**

- [W2-01](W2-01-rules-anti-dilution-board.md) Extract and score anti-dilution and board composition

**Blocks:**

- [W2-04](W2-04-mcp-extract-classify.md) Expose `classify_instrument` and `extract_clauses`
- [W2-05](W2-05-draw-spread.md) Draw the three-card spread
- [W2-15](W2-15-d4-training-export.md) Export D4 extraction training data with a seed guard
- [W3-16](W3-16-run-e8.md) Run E8: test the ontology and the risk scores

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
