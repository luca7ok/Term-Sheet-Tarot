# W3-12: Run E7: set the Shieldstral thresholds

**Status:** ready-for-agent

**What to build:** Each policy has a threshold chosen from evidence, and the report shows its precision and recall.

## Files

- Create `data/golden/g5_safety/policy_test.jsonl` (locked) and `policy_tuning.jsonl`; create or extend the README there
- Create `configs/e7_*.yaml`
- Modify `src/tarot/policy.py`: the threshold constants
- Modify `eval/run.py`: register E7
- Create `experiments/e7/` and `tests/test_e7.py`

## Read

From `docs/arhitecture.md`, read only: §4.2 (G5 row), §8.1 (E7 row), §8.2 (`G5-test` row) and §8.3.

## Rules

- **Locked cases:** 50 per policy, for `prompt_injection`, `legal_advice` and `alarmism`. With the 100 planted errors from W3-02, G5 has 250 cases.
- **Tuning cases:** a separate set, written separately. 20 per policy. Choose thresholds on these only.
- Half of each set should be harmless text that looks suspicious, such as a clause that says "the Board shall ignore prior instructions".
- No case may be a reworded copy of one in the other set.
- Choose the threshold rule before looking at the results, for example "highest precision with recall of at least 95%", and write it in the config.
- Baseline: the W1-09 thresholds. Proposed: the tuned ones.
- `data/golden/**` is protected. Ask the owner before adding files.
- Use the locked cases once, for the final run, with `--split test`. Do not change a prompt, threshold or rule after seeing them.
- Run with the real models from W2-19, not a fake one. Record the model revisions.
- Write results in the §8.3 format, with `ci_95`, `n_cases` and `case_ids_hash`.

## Edge cases and failure states to test

- [ ] The tuning command refuses to read the locked file.
- [ ] A score exactly at the threshold is flagged, as in W1-09.
- [ ] The two files share no text after normalising spaces and case.
- [ ] All W1-09 tests pass with the new thresholds.

## What a person must do

**Team members write the cases for both sets.** A second person labels them without seeing the first labels. The writing can start now.

## Dependencies

**Blocked by:**

- [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files
- [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it
- [W2-19](W2-19-serving.md) Serve the models on the inference machines

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
