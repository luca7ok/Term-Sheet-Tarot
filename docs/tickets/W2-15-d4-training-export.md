# W2-15: Export D4 extraction training data with a seed guard

**Status:** ready-for-agent

**What to build:** `python -m tarot.synthetic export-sft` writes training examples in the extraction format, and cannot produce training data from the seeds reserved for G3.

## Files

- Create `src/tarot/synthetic/seeds.py`: `require_train_seed`, `require_eval_seed`
- Create `src/tarot/synthetic/sft.py`
- Modify `src/tarot/synthetic/__main__.py`: add the `export-sft` command; keep the current one working
- Modify `src/tarot/synthetic/term_sheets.py`: `write_corpus` takes a `split` of `train` or `eval` and checks the seed
- Create `tests/test_sft.py`

## Read

From `docs/arhitecture.md`, read only: §1.3, D4 and D2 rows and "Leakage invariant (D4 vs. G3)".

## Rules

- Training needs `0 <= seed < 100000`. Evaluation needs `seed >= 100000`.
- Each line holds the prompt from W1-03, the target JSON, the seed and the document id. Import the prompt; do not copy it.
- Every evidence quote is a verbatim substring of its span.
- Add a dividend sentence and an Original Issue Price sentence in the exporter, drawn from the same random generator. `make_doc` covers neither, and rule LP-DIV needs cumulative dividends.
- Include examples where an attribute is not stated, with a null target, so the model learns not to guess.
- Output goes to `data/synthetic/`, which git ignores. No G1 text may be included.
- This ticket exports data. It does not train.

## Edge cases and failure states to test

- [ ] Seed boundary: 99999 is accepted for training and rejected for evaluation; 100000 is the reverse; -1 is rejected for both.
- [ ] A rejected seed writes no file.
- [ ] Every target validates as an extracted clause, and passes the W1-03 evidence check.
- [ ] Null targets exist for each optional attribute.
- [ ] The same seed gives a byte-identical file.
- [ ] No G1 document id appears in the output.

## Dependencies

**Blocked by:**

- [W2-02](W2-02-rules-drag-protective.md) Extract and score drag-along and protective provisions

**Blocks:**

- [W2-17](W2-17-composer-training-export.md) Export narration prompts for LoRA B
- [W2-32](W2-32-varied-training-data.md) Make the training data more varied
- [W3-02](W3-02-reading-ocr-test-sets.md) Build the readings, planted-error and OCR test sets

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
