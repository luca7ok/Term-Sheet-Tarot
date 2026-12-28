# W3-03: Run E3: regex, untuned model and LoRA A

**Status:** ready-for-agent

**What to build:** One table shows whether fine-tuning made extraction better, on the 8 checked test filings.

## Files

- Create `src/tarot/slice/regex_baseline.py`
- Create `configs/e3_*.yaml`
- Modify `eval/run.py`: register E3
- Create `experiments/e3/`: results and a short report
- Create `tests/test_e3.py`

## Read

From `docs/arhitecture.md`, read only: §8.1 (E3 row), §8.2 (G1 rows) and §8.3.

## Rules

- Three systems, same cases: regex, untuned `Qwen3.5-4B`, and the same model with LoRA A. The harness compares two at a time.
- Metrics: F1 per clause type, exact match per attribute, and the share of quotes found in their span.
- Write the regex baseline from the dev filings only.
- Use the locked cases once, for the final run, with `--split test`. Do not change a prompt, threshold or rule after seeing them.
- Run with the real models from W2-19, not a fake one. Record the model revisions.
- Write results in the §8.3 format, with `ci_95`, `n_cases` and `case_ids_hash`.
- Report the result as it is, also if LoRA A does not win.
- Claude made the original labels and some training labels. Say so in the report.

## Edge cases and failure states to test

- [ ] A perfect fake extractor scores 1.0 and an empty one scores 0.
- [ ] A missing clause counts against recall, and an invented one against precision.
- [ ] `needs_review` counts as no answer, not as correct.
- [ ] All three systems have the same `case_ids_hash`.

## What a person must do

A person runs the W2-16 notebook on the H100 and copies the adapter to the serving machine.

## Dependencies

**Blocked by:**

- [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it
- [W2-16](W2-16-notebook-lora-a.md) Write the LoRA A training notebook
- [W2-19](W2-19-serving.md) Serve the models on the inference machines
- [W3-01](W3-01-check-test-labels.md) Check the labels of the 8 test filings

**Blocks:**

- [W3-06](W3-06-demo-video.md) Record the demo video

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
