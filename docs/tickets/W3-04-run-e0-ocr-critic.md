# W3-04: Run E0, the OCR check and the critic test

**Status:** ready-for-agent

**What to build:** The report shows how the whole chain does on real clauses, how well scans are read, and how many planted mistakes the critic catches.

## Files

- Create `configs/e0_*.yaml`, `configs/ocr_*.yaml` and `configs/e5_critic.yaml`
- Modify `eval/run.py`: register the three runs
- Create `experiments/e0/`, `experiments/ocr/` and `experiments/e5/`
- Create `tests/test_e0_ocr_critic.py`

## Read

From `docs/arhitecture.md`, read only: §8.1 (E0, E5 and OCR rows), §8.2 (G3 and G5 rows) and §8.3.

## Rules

- **E0:** 10 real liquidation preference clauses from the dev filings. Report quotes in span, rule match, rank correlation, and the time per reading. Reading time has no target.
- **OCR:** compare one engine with two. **Report counts, such as "37 of 41 key numbers", never percentages alone**, because 10 documents is a small sample. Also count the mistakes both engines made in the same way.
- **Critic:** the share of the 100 planted errors caught, per kind and per clause type, and the false alarms on correct paragraphs. The target is at least 95%.
- **G3 cards:** the share of the 40 readings with the right three cards.
- **Attribute faithfulness (E5):** the share of facts in the finished G3 readings that match the document. Code compares each stated fact with the labels of the G3 case. There is no baseline, so put the rate, the number of facts and **a list of every mismatch** in the report, not in the §8.3 comparison file.
- Use the locked cases once, for the final run, with `--split test`. Do not change a prompt, threshold or rule after seeing them.
- Run with the real models from W2-19, not a fake one. Record the model revisions.
- Write results in the §8.3 format, with `ci_95`, `n_cases` and `case_ids_hash`.

## Edge cases and failure states to test

- [ ] A critic that rejects everything gets 100% caught and a visible false-alarm count.
- [ ] The OCR report shows a count and its total for every number.
- [ ] A case that crashes is counted as a failure, not left out.
- [ ] A reading with one wrong fact out of ten gives 90%, and that fact is in the mismatch list with the expected value.

## What a person must do

Two people rate the risk of the 10 E0 clauses without seeing the scores. The rank correlation needs these ratings.

## Dependencies

**Blocked by:**

- [W1-07](W1-07-slice-cli.md) Run the liquidation preference slice end to end
- [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it
- [W1-16](W1-16-ocr-second-reader.md) Re-read key OCR numbers with a second engine
- [W2-12](W2-12-mcp-reading-tools.md) Compose and verify the full reading over MCP
- [W2-19](W2-19-serving.md) Serve the models on the inference machines
- [W3-02](W3-02-reading-ocr-test-sets.md) Build the readings, planted-error and OCR test sets

**Blocks:**

- [W3-06](W3-06-demo-video.md) Record the demo video

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
