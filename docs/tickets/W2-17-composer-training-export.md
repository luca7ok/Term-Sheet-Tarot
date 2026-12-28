# W2-17: Export narration prompts for LoRA B

**Status:** ready-for-agent

**What to build:** `python -m tarot.synthetic export-composer` writes narration prompts for every card and orientation, for the LoRA B notebook to generate from and train on.

## Files

- Create `src/tarot/synthetic/composer.py`
- Modify `src/tarot/synthetic/__main__.py`
- Create `tests/test_composer_export.py`

## Read

From `docs/arhitecture.md`, read only: §3.4 and §1.3 ("Leakage invariant").

## Rules

- Each line holds the W2-12 composer prompt, the suit, rank and orientation, the deny list version and the seed. Import the prompt; do not copy it.
- No clause, number, quote or other deal fact appears in any line.
- There are only 60 combinations (3 suits, 10 ranks, 2 orientations). Write several lines for each, and mark whole combinations as train or validation, so validation tests cards the model has not seen.
- Use the same seed guard as W2-15.
- Export the deny list with the file, because the notebook cannot import `tarot`.

## Edge cases and failure states to test

- [ ] Seed boundary: 99999 is accepted, 100000 is rejected and writes no file.
- [ ] All 60 combinations appear, and none is in both train and validation.
- [ ] Every prompt equals the one W2-12 builds for that card.
- [ ] The same seed gives a byte-identical file.

## Dependencies

**Blocked by:**

- [W2-12](W2-12-mcp-reading-tools.md) Compose and verify the full reading over MCP
- [W2-15](W2-15-d4-training-export.md) Export D4 extraction training data with a seed guard

**Blocks:**

- [W2-18](W2-18-notebook-lora-b.md) Write the LoRA B training notebook

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
