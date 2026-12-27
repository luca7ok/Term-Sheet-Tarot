# W2-18: Write the LoRA B training notebook

**Status:** ready-for-agent

**What to build:** A team member opens one notebook, uploads the W2-17 file, and gets a trained composer adapter.

## Files

- Create `notebooks/train_lora_b.ipynb`
- Modify `tests/test_notebooks.py`: run the same checks on both notebooks

## Read

From `docs/arhitecture.md`, read only: §7.1 (Composer row) and §3.4.

## Rules

- **Notebook only**, standalone, with the same recipe, packages and seed guard as `train_lora_a.ipynb`.
- Before training, the untuned base model paraphrases each template paragraph. Keep a paraphrase only if every listed number, quote and card name survives and no new number appears. Otherwise keep the template text.
- Print how many paraphrases were kept.
- Last cells: the share of validation outputs that pass the same filter, for the base model and for the adapter. LoRA B is worth keeping only if it does better.
- Do not use an external LLM API for paraphrasing.

## Edge cases and failure states to test

- [ ] All W2-16 notebook checks pass for this file too.
- [ ] The test runs the filter cell on small examples: a changed number, a dropped quote, an added number and a wrong card name are each rejected; a faithful paraphrase is kept.
- [ ] Seed boundary: 99999 passes, 100000 stops the notebook.

## Dependencies

**Blocked by:**

- [W2-16](W2-16-notebook-lora-a.md) Write the LoRA A training notebook
- [W2-17](W2-17-composer-training-export.md) Export composer training data

**Blocks:** nothing in Waves 0 to 2

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
