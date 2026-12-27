# W2-17: Export composer training data

**Status:** ready-for-agent

**What to build:** `python -m tarot.synthetic export-composer` writes fact sheets with their correct template paragraphs, for the LoRA B notebook to paraphrase and train on.

## Files

- Create `src/tarot/synthetic/composer.py`
- Modify `src/tarot/synthetic/__main__.py`
- Create `tests/test_composer_export.py`

## Read

From `docs/arhitecture.md`, read only: §3.4 and §1.3 ("Leakage invariant").

## Rules

- Build fact sheets from synthetic clauses with the real rule engine, payout and card code.
- Each line holds the W2-12 composer prompt, the template paragraph, the numbers and quotes that must survive paraphrasing, the card name, and the seed.
- Use the same seed guard as W2-15.
- Payout inputs are drawn from the seed and recorded.

## Edge cases and failure states to test

- [ ] Seed boundary: 99999 is accepted, 100000 is rejected and writes no file.
- [ ] Every template paragraph passes checks 1 to 5 of the critic.
- [ ] Upright and reversed cards both appear, for all three positions.
- [ ] "Insufficient data" positions are not exported, because no model writes them.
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
