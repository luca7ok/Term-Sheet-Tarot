# W2-32: Make the training data more varied

**Status:** ready-for-agent

**What to build:** LoRA A trains on legal wording it has not memorised: reworded synthetic term sheets, plus a small set of real clauses.

## Files

- Create `src/tarot/synthetic/reword.py`
- Modify `src/tarot/synthetic/__main__.py`
- Create `data/training/README.md`: sources, models, counts and rejected rows
- Create `tests/test_reword.py`

## Read

From `docs/arhitecture.md`, read only: §1.3 (D4 row and "Leakage invariant (D4 vs. G3)") and §1.5 (Compute / API budget row).

## Rules

- Claude Sonnet rewords the W2-15 examples offline. Claude Opus labels the real EDGAR clauses. Neither ever runs in the app or sees an uploaded document.
- Before the first call, read the current terms for the account in use and record in the README that training a narrow extractor is allowed. If it is unclear, stop and ask.
- Keep a reworded example only if every value and quote still passes the W1-03 and W1-12 checks. Do not repair a failed one.
- Real clauses never come from the 30 G1 filings or from the G3 filings. Compare ids and also exact text.
- Mark each row as `synthetic`, `reworded` or `real`, and keep its seed or document id.
- The API key comes from the environment. Tests use a fake client.
- LoRA B data is not made here. It stays with the open model in W2-18.

## Edge cases and failure states to test

- [ ] A rewording that changes 1.5x to 1x is dropped and counted.
- [ ] A rewording that loses the quote is dropped.
- [ ] Seed boundary: 99999 is accepted, 100000 stops the export.
- [ ] A G1 or G3 filing id, or the same text under another id, stops the export.
- [ ] Null targets stay null after rewording.
- [ ] The README counts match the file.

## What a person must do

One team member spot-checks the real-clause labels and records how many were checked and how many were wrong.

## Dependencies

**Blocked by:**

- [W2-15](W2-15-d4-training-export.md) Export D4 extraction training data with a seed guard

**Blocks:**

- [W2-16](W2-16-notebook-lora-a.md) Write the LoRA A training notebook

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
