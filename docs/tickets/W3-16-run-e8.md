# W3-16: Run E8: test the ontology and the risk scores

**Status:** ready-for-agent

**What to build:** The report shows whether the hand-built ontology improves search, and whether the risk scores agree with what people think is risky.

## Files

- Create `data/golden/risk_ratings/`: the ratings and a README
- Modify `src/tarot/retrieval/search.py`: optional query expansion with `expand` from the ontology
- Create `configs/e8_*.yaml`
- Modify `eval/run.py`: register E8
- Create `experiments/e8/`: results and a short report
- Create `tests/test_e8.py`

## Read

From `docs/arhitecture.md`, read only: §4.2 (G2 and G3 rows), §8.1 (E8 row) and §8.3. Use `src/tarot/ontology/patterns.py` for the edges and patterns.

## Rules

- **Part 1, search:** the change in Recall@10 on G2 with and without query expansion. Everything else is the same. Use the default search mode, so this does not wait for W2-10.
- Expansion is off by default. Turn it on only if the dev split shows a gain.
- Report generated and hand-written questions separately. Expansion should matter most for multi-hop questions.
- **Part 2, risk:** agreement between the rule scores and people's ratings of the G3 clauses. Report the rank correlation per clause type, and how well the two people agree with each other.
- Also compare readings that match an ontology pattern with readings that do not: do people rate them as riskier?
- **Weights:** people also rate clauses from the dev filings. The spec gives no number; suggestion: 10 per clause type. Use only these to propose new weights, never the G3 ratings.
- This ticket proposes weights. It does not change `rules/`, because that also changes exact-score tests and the expected G3 cards. If the owner accepts a proposal, it is a separate ticket that merges before the final W3-04 run.
- `data/golden/**` is protected. Ask the owner before adding files.
- Use the locked cases once, for the final run, with `--split test`. Do not change a prompt, threshold or rule after seeing them.
- Write results in the §8.3 format, with `ci_95`, `n_cases` and `case_ids_hash`.

## Edge cases and failure states to test

- [ ] With expansion off, search results are the same as before.
- [ ] Expansion never returns a chunk from another document.
- [ ] A clause type with no expansion edges gives the same results either way.
- [ ] Scores and ratings in the same order give a correlation of 1, and in opposite order -1.
- [ ] All ratings equal: "not defined", not 0.
- [ ] A clause without a score (`missing_evidence`, `conflict_detected`, `needs_review`) is left out and counted.

## What a person must do

**Two team members rate the risk of each clause** as low, medium or high for the founders, without seeing the scores or each other's ratings. They rate the dev clauses, which can start now, and the G3 clauses once W3-02 is done.

## Dependencies

**Blocked by:**

- [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it
- [W2-02](W2-02-rules-drag-protective.md) Extract and score drag-along and protective provisions
- [W3-02](W3-02-reading-ocr-test-sets.md) Build the readings, planted-error and OCR test sets
- [W3-08](W3-08-g2-hand-written.md) Write the multi-hop and precedent questions for G2

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
