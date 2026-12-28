# W1-16: Re-read key OCR numbers with a second engine

**Status:** ready-for-agent

**What to build:** RapidOCR reads each key number again. If both engines agree, the clause is scored. If they differ, the user is asked.

## Files

- Create `src/tarot/ingest/second_reader.py`
- Modify `src/tarot/slice/extract.py` or the function W1-15 left for this
- Modify `pyproject.toml` and `uv.lock` only if RapidOCR is not already installed with the `documents` extra
- Create `tests/test_second_reader.py`

## Read

From `docs/arhitecture.md`, read only: §1.4 ("OCR numbers are read twice"), and the Failed Check (Schema / Extraction) row of the §2.2 table.

## Rules

- RapidOCR reads the stored page image. It runs on CPU.
- Compare numbers, not text: `1.5x` and `1.5 times` agree.
- Find the number near the same surrounding words. If the second reading cannot be matched, it is "cannot be compared", which counts as a difference.
- Agreement removes the OCR reason for `needs_review`. Other reasons, such as a W1-12 failure, stay.
- Record both readings in the run trace.
- The two engines share a model family and can make the same mistake. W3-04 measures how often. Do not claim the number is certain.

## Edge cases and failure states to test

- [ ] Both read 1.5: `ok`.
- [ ] One reads 1.5 and the other 15: `needs_review`, with both readings in the trace.
- [ ] The second reader finds nothing: `needs_review`.
- [ ] The number occurs twice on the page with different values: matched by its surrounding words, not by position in the list.
- [ ] A clause already in `conflict_detected` stays there.
- [ ] A digital page makes no RapidOCR call.

## Dependencies

**Blocked by:**

- [W1-12](W1-12-quote-supports-value.md) Check that a quote supports its value
- [W1-13](W1-13-conflict-rules.md) Fix the unnamed-series and seniority conflict rules
- [W1-15](W1-15-ocr-pages.md) Read scanned pages with OCR

**Blocks:**

- [W3-04](W3-04-run-e0-ocr-critic.md) Run E0, the OCR check and the critic test

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
