# W2-18: Write the LoRA B training notebook

**Status:** ready-for-agent

**What to build:** A team member opens one notebook, uploads the W2-17 file, and gets a trained composer adapter.

## Files

- Create `notebooks/train_lora_b.ipynb`
- Modify `tests/test_notebooks.py`: run the same checks on both notebooks

## Read

From `docs/arhitecture.md`, read only: §7.1 (Composer row), §3.4 and §3.5.

## Rules

- **Notebook only**, standalone, with the same recipe, packages and seed guard as `train_lora_a.ipynb`.
- Before training, an open model on the H100 writes several narrations for each prompt. Keep one only if it passes the narration check of W2-12: no number, no term from the deny list, no other card's name.
- Print how many were kept for each card. Stop if any train combination has none.
- A person reads a sample before training and removes dull or repeated ones.
- Last cells: the share of validation outputs that pass the same filter, for the base model and for the adapter. LoRA B is worth keeping only if it does better.
- Do not use an external LLM API to write narrations.

## Edge cases and failure states to test

- [ ] All W2-16 notebook checks pass for this file too.
- [ ] The test runs the filter cell on small examples: a number in digits, a number in words, a deny-list term and another card's name are each rejected; a clean narration is kept.
- [ ] The filter cell and the W2-12 check give the same result on the W2-12 examples.
- [ ] Seed boundary: 99999 passes, 100000 stops the notebook.

## What a person must do

Read a sample of the narrations, then run the notebook on the H100 and keep the adapter. W3-05 needs it.

## Dependencies

**Blocked by:**

- [W2-16](W2-16-notebook-lora-a.md) Write the LoRA A training notebook
- [W2-17](W2-17-composer-training-export.md) Export narration prompts for LoRA B

**Blocks:**

- [W3-05](W3-05-run-e5-narration.md) Run the E5 narration comparison

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
