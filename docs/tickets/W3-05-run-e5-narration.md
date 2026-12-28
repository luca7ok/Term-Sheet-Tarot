# W3-05: Run the E5 narration comparison

**Status:** ready-for-agent

**What to build:** The report shows whether LoRA B writes better narration than the untuned model.

## Files

- Create `configs/e5_narration_*.yaml`
- Modify `eval/run.py`: register the comparison
- Create `experiments/e5/narration.md`

## Read

From `docs/arhitecture.md`, read only: §3.4, §3.5, §8.1 (E5 row), §8.2 (G3 rows) and §8.3.

## Rules

- Two measures: the share of narrations that pass the check at the first attempt, and which version people prefer.
- Preference is blind: random order, no labels, the same card for both.
- Run with the real models from W2-19, not a fake one. Record the model revisions.
- Write results in the §8.3 format, with `ci_95`, `n_cases` and `case_ids_hash`.
- The narration holds no facts, so this says nothing about correctness. State that in the report.
- LoRA B is on the cut list. If it is cut, this ticket is cut too, and the video does not need it.

## Edge cases and failure states to test

- [ ] The order of the two versions is random, recorded, and hidden from the person choosing.
- [ ] Two equal texts can be answered with "no preference".
- [ ] The pass rate counts first attempts only.

## What a person must do

At least two people choose between the pairs without knowing which model wrote which.

## Dependencies

**Blocked by:**

- [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it
- [W2-18](W2-18-notebook-lora-b.md) Write the LoRA B training notebook
- [W2-19](W2-19-serving.md) Serve the models on the inference machines
- [W3-02](W3-02-reading-ocr-test-sets.md) Build the readings, planted-error and OCR test sets

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
