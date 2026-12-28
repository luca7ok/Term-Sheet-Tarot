# W3-02: Build the readings, planted-error and OCR test sets

**Status:** ready-for-agent

**What to build:** The final runs have locked cases for complete readings (G3), planted mistakes (part of G5) and scanned pages.

## Files

- Create `data/golden/g3_readings/`, `data/golden/g5_safety/planted_errors.jsonl` and `data/golden/ocr/`, each with a README
- Create `src/tarot/golden/planted.py`
- Create `tests/test_final_sets.py`

## Read

From `docs/arhitecture.md`, read only: §4.1, §4.2 (G3, G5 and OCR rows) and "Leakage invariant (D4 vs. G3)" in §1.3.

## Rules

- **G3:** 40 cases, 25 synthetic and 15 real-derived. Synthetic seeds are 100000 or higher. Each case holds the expected clauses, scores and three cards.
- Expected cards are worked out from the labels and the rules by hand or by a separate check, not copied from the system's output.
- **G5, planted errors:** 100 paragraphs, each with one known mistake: a wrong number, reversed meaning, wrong card, false citation or invented statement. Cover all five clause types. Add correct paragraphs too, so false alarms can be counted.
- **OCR:** 10 term sheets printed and scanned, with known text and key numbers. Include poor scans and one mixed PDF.
- `data/golden/**` is protected. Ask the owner before adding files.
- The policy cases of G5 are made in W3-12, not here.

## Edge cases and failure states to test

- [ ] Every G3 synthetic seed is 100000 or higher, and no G3 filing appears in the W2-15 or W2-32 output.
- [ ] Each planted paragraph differs from its correct version in one way only.
- [ ] The counts are exactly 40, 100 and 10.
- [ ] Each README gives its version, sources and who checked it.

## What a person must do

A person prints and scans the 10 term sheets and types their key numbers. A second person checks the 15 real-derived G3 cases and a sample of the planted errors.

## Dependencies

**Blocked by:**

- [W2-15](W2-15-d4-training-export.md) Export D4 extraction training data with a seed guard

**Blocks:**

- [W3-04](W3-04-run-e0-ocr-critic.md) Run E0, the OCR check and the critic test
- [W3-05](W3-05-run-e5-narration.md) Run the E5 narration comparison
- [W3-16](W3-16-run-e8.md) Run E8: test the ontology and the risk scores

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
