# W2-16: Write the LoRA A training notebook

**Status:** ready-for-agent

**What to build:** A team member opens one notebook on a free or university GPU, uploads the W2-15 file, and gets a trained extraction adapter.

## Files

- Create `notebooks/train_lora_a.ipynb`
- Create `tests/test_notebooks.py`

## Read

From `docs/arhitecture.md`, read only: §7.1 (Reader row) and §1.3 ("Leakage invariant").

## Rules

- **Notebook only.** Do not add a training script, and do not train locally.
- Standalone: it installs its own pinned packages and does not import `tarot`. Its only input is the JSONL file.
- Recipe: Unsloth, bf16 LoRA, r = 16, alpha = 32, base `Qwen3.5-4B` (`[Unverified]`: confirm the model id and the current Unsloth API in their documentation first).
- First data cell: stop if any row has `seed >= 100000` or no seed.
- Split train and validation by document, not by row.
- Last cells: attribute exact match on the validation split, then save the adapter with a small JSON file holding the base revision, data hash and settings.
- Commit without outputs. Do not evaluate on G1; that is E3.

## Edge cases and failure states to test

- [ ] The test reads the notebook as JSON: it is valid, every code cell parses once `%` lines are removed, and there are no saved outputs.
- [ ] The test finds no `import tarot` and no path under `data/golden`.
- [ ] The test runs the seed guard cell on small files: seed 99999 passes; 100000 and a missing seed stop it.
- [ ] No §2.2 state applies at training time. Null targets for missing attributes must be kept, not dropped.
- [ ] `ruff check` also covers notebooks, so it must pass.

## Dependencies

**Blocked by:**

- [W2-15](W2-15-d4-training-export.md) Export D4 extraction training data with a seed guard

**Blocks:**

- [W2-18](W2-18-notebook-lora-b.md) Write the LoRA B training notebook

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
