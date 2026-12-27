# W0-01: Add mypy to the gates and add the project dependencies

**Status:** ready-for-agent

**What to build:** `bash scripts/verify.sh` and CI also run `mypy src/`, and the current code passes with no suppressions. Later tickets can then use one done rule. It also adds every dependency that later tickets need, so no other ticket has to edit `pyproject.toml`.

## Files

- Modify `pyproject.toml`: **dependencies only** (approved). Dev group: `mypy`, `types-PyYAML`, `types-networkx`. Main: `pyyaml`, `openpyxl`, `pydantic-ai`. New optional extra `documents`: `docling`. New optional extra `forecast`: the Timestral runtime, if its package is confirmed
- Modify `uv.lock` (through `uv lock`)
- Modify `scripts/verify.sh` and `.github/workflows/ci.yml`: add `uv run mypy src/` after the ruff steps
- Modify `src/tarot/golden/g2.py` and `src/tarot/golden/prelabel_recall.py`: turn the four `# noqa: E731` lambdas into `def`s
- Modify any other `src/tarot/**` file that mypy reports

## Read

From `docs/arhitecture.md`, read only: nothing. This ticket is tooling only.

## Rules

- Fix type errors in the code. Do not add `# type: ignore`.
- Do not touch `[tool.ruff]`, `[tool.pytest]` or any mypy setting. Run mypy with its defaults.
- For the optional `sentence_transformers` and `torch`, which CI does not install, load the module with `importlib.import_module`. That needs no mypy override. If something still cannot pass without a setting, stop and ask.
- PydanticAI and Timestral are `[Unverified]`. Confirm the package names and licences in their documentation before adding them. If the Timestral package cannot be confirmed, leave it out and say so.
- CI does not install the `embed` extra, so mypy must pass without it.

## Edge cases and failure states to test

- [ ] No §2.2 state applies: behaviour does not change.
- [ ] All existing tests pass with their assertions unchanged. `tests/test_golden_data.py` still reproduces the G2 file byte for byte.
- [ ] `grep -rnE 'noqa|type: ignore' src tests` returns nothing.
- [ ] Plant a type error, confirm `verify.sh` exits non-zero, then remove it.
- [ ] `git diff pyproject.toml` shows changes to dependency lists only.

## Dependencies

**Blocked by:** none, can start now

**Blocks:**

- [W0-02](W0-02-clause-contracts.md) Add the extracted-clause and failure-state contracts
- [W1-08](W1-08-document-id-guard.md) Stop uploads from overwriting other documents
- [W1-10](W1-10-pdf-docx.md) Ingest digital PDF and DOCX files
- [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it
- [W2-07](W2-07-forecast-market.md) Forecast a market series with Timestral

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
