# W3-07: Test that the system admits when the answer is not there

**Status:** ready-for-agent

**What to build:** The report shows how often the system correctly says "Not stated in the uploaded document." instead of inventing an answer.

## Files

- Create `data/golden/g2_qa/unanswerable.jsonl`; modify `data/golden/g2_qa/README.md`
- Modify `eval/run.py`: register the test
- Create `configs/g2_unanswerable_*.yaml` and `experiments/g2_unanswerable/`
- Create `tests/test_unanswerable.py`

## Read

From `docs/arhitecture.md`, read only: §4.2 (G2 row), §8.2 (`G2-test` Unanswerable row), §8.3, and the Missing Evidence row of the §2.2 table.

## Rules

- **Data:** 30 questions, part of the 100 hand-written ones. Use the existing G2 row schema with `answerable: false` and no spans.
- Questions must be plausible for the document, for example its revenue, or a clause it does not have. Search the whole filing before calling a question unanswerable.
- Split by filing: questions on the 8 test filings are locked, the others are dev. Neither part may be empty.
- The metric is the correct refusal rate. A refusal is the exact §2.2 text, so code can score it.
- Suggestion: also report wrong refusals on the answerable test rows. A system that always refuses would otherwise score 100%.
- Baseline: the same model without the refusal rule. Proposed: the tutor as it is. Everything else is the same.
- Also measure the follow-up answer time, from question to checked answer. Report the median and the 95th percentile, the number of questions and the machine. There is no target.
- `data/golden/**` is protected. Ask the owner before adding the file.
- Use the locked cases once, for the final run, with `--split test`. Do not change a prompt, threshold or rule after seeing them.
- Run with the real models from W2-19, not a fake one. Record the model revisions.
- Write results in the §8.3 format, with `ci_95`, `n_cases` and `case_ids_hash`.

## Edge cases and failure states to test

- [ ] An answer that refuses in other words is counted as wrong and listed.
- [ ] A refusal that adds an invented detail is counted as wrong.
- [ ] No question is about a value G1 records for that filing.
- [ ] A tutor error is a failure, not a refusal.

## What a person must do

**One person writes the 30 questions** and a second person confirms, by searching the filing, that the answer is not there. This can start now.

## Dependencies

**Blocked by:**

- [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it
- [W2-14](W2-14-tutor-agent.md) Answer follow-up questions with the tutor agent
- [W2-19](W2-19-serving.md) Serve the models on the inference machines

**Blocks:**

- [W3-09](W3-09-llm-judge.md) Grade G2 answers with a judge model that people have checked

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
