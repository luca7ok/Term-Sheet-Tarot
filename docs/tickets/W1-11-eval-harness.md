# W1-11: Build the evaluation harness and rerun E1 through it

**Status:** ready-for-agent

**What to build:** `python -m eval.run` compares a baseline and a proposed config on the same cases and writes the §8.3 result file. E1 (C0 against C2) is the first experiment on it.

## Files

- Create `eval/__init__.py` and `eval/run.py`
- Create `src/tarot/schemas/eval_result.py`: `EvalResult`, `MetricResult`
- Create `configs/e1_baseline_c0.yaml` and `configs/e1_proposed_c2.yaml`
- Modify `src/tarot/retrieval/evaluate.py`: return per-question scores as well as the means
- Create an empty root `conftest.py`, so pytest can import the root `eval/` package without a settings change
- Create `tests/test_eval_run.py`

## Read

From `docs/arhitecture.md`, read only: §8.3 only.

## Rules

- Arguments exactly as in §8.3: `--exp-id`, `--dataset-version`, `--corpus-snapshot`, `--baseline`, `--proposed`, `--out`.
- `case_ids_hash` is the SHA-256 of the sorted case ids. Both configs must score the same ids, or the run fails.
- `ci_95` is a bootstrap of the difference, resampling **filings**, as `experiments/e1/analyze.py` does. Use a fixed seed.
- An experiment is a function in a plain dict keyed by id. No plugin system.
- Fail if the dataset version or snapshot in the data differs from the arguments.
- Use the dev split. Reading a locked test set needs an explicit `--split test`, which prints a warning.
- For the E1 rerun use `--out experiments/e1/results-harness.json`. The §8.3 path `experiments/E1/results.json` is the same file as the recorded `experiments/e1/results.json` on macOS, and would overwrite it.

## Edge cases and failure states to test

- [ ] The output matches the §8.3 schema, and `delta` equals `proposed - baseline`.
- [ ] Identical configs give a delta of 0 and an interval of `[0, 0]`.
- [ ] A wrong dataset version, wrong snapshot, unknown experiment id or bad YAML exits non-zero and writes no file.
- [ ] `case_ids_hash` does not depend on row order, and changes when one id changes.
- [ ] Two runs give the same intervals.
- [ ] Zero cases is an error, not a division by zero.
- [ ] The existing metric tests pass unchanged.

## Dependencies

**Blocked by:**

- [W0-01](W0-01-toolchain.md) Add mypy to the gates and add the project dependencies

**Blocks:**

- [W2-10](W2-10-hybrid-rerank.md) Add hybrid search and reranking, and run E2
- [W3-03](W3-03-run-e3.md) Run E3: regex, untuned model and LoRA A
- [W3-04](W3-04-run-e0-ocr-critic.md) Run E0, the OCR check and the critic test
- [W3-05](W3-05-run-e5-narration.md) Run the E5 narration comparison
- [W3-07](W3-07-unanswerable-test.md) Test that the system admits when the answer is not there
- [W3-09](W3-09-llm-judge.md) Grade G2 answers with a judge model that people have checked
- [W3-11](W3-11-run-e4.md) Run E4: the agent against a fixed pipeline
- [W3-12](W3-12-run-e7.md) Run E7: set the Shieldstral thresholds
- [W3-15](W3-15-run-e6.md) Run E6: test the market forecast on past quarters
- [W3-16](W3-16-run-e8.md) Run E8: test the ontology and the risk scores

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
