# W1-13: Fix the unnamed-series and seniority conflict rules

**Status:** ready-for-agent

**What to build:** A clause that names no series, but contradicts a named one, stops being scored. Two seniority statements that can both be true stop blocking a valid clause.

## Files

- Modify `src/tarot/slice/locate.py`: `_merge` and the grouping in `extract_document`
- Modify `tests/test_locate.py`: only the two assertions below, plus new tests

## Read

From `docs/arhitecture.md`, read only: the Conflicting Evidence row of the §2.2 table.

## Rules

- **Unnamed series:** if a clause with no series states a different value from a named one for the same attribute, both become `needs_review`. An attribute that only one of them states is not a difference.
- With several named series, only the named clauses that the unnamed one contradicts change status.
- **Seniority:** `senior_to_common` and `pari_passu_with_preferred` are compatible. The merged value is `pari_passu_with_preferred`, with its own quote, because it is the one that says how the preferred series rank.
- Only that pair is compatible. Every other pair of different seniority values is still a conflict.
- Two different named series stay separate, as today.

## Edge cases and failure states to test

- [ ] Unnamed clause with the same values as the named one: both stay `ok`.
- [ ] Unnamed clause against Series A (differs) and Series B (same): Series A and the unnamed clause are `needs_review`; Series B is `ok`.
- [ ] The seniority pair gives the same result in either document order.
- [ ] `senior_to_prior_preferred` against `pari_passu_with_preferred` is still `conflict_detected`, holds both pairs, and only that attribute is null. This keeps the coverage the second assertion below had.

## Existing assertions that change (approved by the owner)

Only these two changes are approved. No other existing assertion changes.

**1. `test_an_unnamed_or_different_series_is_never_merged_into_another`**, the `None` case only. Series A states 1x and the unnamed clause states 1.5x.

| | Expected `(series, status)` |
| --- | --- |
| Old | `[("Series A", Status.ok), (None, Status.ok)]` |
| New | `[("Series A", Status.needs_review), (None, Status.needs_review)]` |

The `"Series A-1"` and `"Series A-1 Preferred Stock"` cases keep the old result: both `ok`.

**2. `test_only_the_conflicting_attribute_becomes_null`**. One section says "before the common", the other "ranks equally".

| | `status` | `attributes` (nulls left out) | `conflicts` |
| --- | --- | --- | --- |
| Old | `conflict_detected` | `{"multiple": 1.0}` | one `seniority` entry with both `(value, span)` pairs |
| New | `ok` | `{"multiple": 1.0, "seniority": "pari_passu_with_preferred"}` | empty |

Rename the second test to match what it now checks.

## Dependencies

**Blocked by:**

- [W1-04](W1-04-locate-and-merge.md) Handle a missing clause and conflicting clauses

**Blocks:**

- [W1-16](W1-16-ocr-second-reader.md) Re-read key OCR numbers with a second engine
- [W2-01](W2-01-rules-anti-dilution-board.md) Extract and score anti-dilution and board composition
- [W2-20](W2-20-confirm-value.md) Let the user confirm or correct a value

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened beyond the approved changes above
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
