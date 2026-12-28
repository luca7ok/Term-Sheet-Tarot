# W3-01: Check the labels of the 8 test filings

**Status:** ready-for-human

**What to build:** The results of E3 rest on labels that people have checked, not only on labels made by Claude.

## Files

- Create `data/golden/g1_extraction/agreement/test_human_a.json` and `test_human_b.json`
- Modify `data/golden/g1_extraction/README.md`: the method, κ and the changes
- Modify `data/golden/g1_extraction/g1.json` only for corrections both people agree on

## Read

From `docs/arhitecture.md`, read only: §4.1 and the G1 row of §4.2. Also read `docs/annotation-guide.md`.

## Rules

- The filings are the 8 in `data/golden/g2_qa/test_documents.txt`.
- `data/golden/**` is protected. Ask the owner before changing `g1.json`.
- Report κ against each other and against the Claude labels, using `tarot.golden.kappa`.
- All other G1 labels are reported as made by Claude.
- A changed label means a new `dataset_version`, and `generated.jsonl` in G2 must be rebuilt.

## Checks

- [ ] Both files cover all 8 filings.
- [ ] Every disagreement has a recorded decision.
- [ ] `tests/test_golden_data.py` passes after the rebuild.

## What a person must do

**Two team members label the 8 filings separately**, without seeing each other's labels or Claude's. Then they settle the differences together. If only one person is available, report it as a single review with no agreement score.

## Dependencies

**Blocked by:** none, can start now

**Blocks:**

- [W3-03](W3-03-run-e3.md) Run E3: regex, untuned model and LoRA A

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every check above passes, and `pytest` passes
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
