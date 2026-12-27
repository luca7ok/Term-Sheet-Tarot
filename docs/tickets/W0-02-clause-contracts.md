# W0-02: Add the extracted-clause and failure-state contracts

**Status:** ready-for-agent

**What to build:** One Pydantic model describes what the reader extracted, what evidence supports it, and which §2.2 state it is in. Partial and conflicting extractions can be represented without inventing a value.

## Files

- Create `src/tarot/schemas/status.py`: `Status`, `AttributeConflict`, `RowError`
- Create `src/tarot/schemas/extraction.py`: `Evidence`, `LiquidationPreferenceAttributes`, `ExtractedClause`, `to_gold`
- Modify `src/tarot/schemas/__init__.py`: export the `status.py` names only
- Create `tests/test_extraction_schema.py`

## Read

From `docs/arhitecture.md`, read only: §3.2 (JSON example) and the Failure State Contract table in §2.2.

## Rules

- `Status` values: `ok`, `missing_evidence`, `conflict_detected`, `needs_review`.
- Liquidation preference attributes use the §3.2 names: `multiple`, `participating`, `participation_cap_multiple`, `seniority`, `dividends_included`, `original_issue_price`. All are nullable and default to `None`. `None` means "not stated", never a guess.
- `seniority` values: `senior_to_common`, `senior_to_prior_preferred`, `pari_passu_with_preferred`, `junior_to_prior_preferred`. `dividends_included` values: `none`, `declared_unpaid_only`, `cumulative`.
- `Evidence` holds a quote **and its own span**. In the §3.2 example the Original Issue Price quote comes from a definition outside the clause spans, so a clause-level span is not enough.
- `AttributeConflict` holds the attribute name and at least two `(value, span)` pairs with different values.
- `RowError` holds row, column and message. Spreadsheet loaders use it.
- Validators: every non-null attribute has evidence, and no evidence exists for a null one. `conflict_detected` requires at least one conflict, and the conflicting attribute is null. `missing_evidence` means no attributes and no evidence.
- Do **not** change `src/tarot/ontology/clauses.py`: G1 labels and G2 rows depend on it. `to_gold(clause, sole_series: bool)` maps to the existing `LiquidationPreference`.
- `to_gold` maps the last three seniority values to `senior`, `pari_passu` and `junior`. `senior_to_common` says nothing about other preferred stock, so it maps to `pari_passu` only when `sole_series` is true. It returns `None` when the mapping is not certain or a required attribute is null.
- Do not export `extraction.py` from `schemas/__init__.py`. It imports `tarot.ontology`, which imports `tarot.schemas`, so that would be a circular import.

## Edge cases and failure states to test

- [ ] `missing_evidence`: valid with no attributes; rejected if an attribute is set.
- [ ] `conflict_detected`: rejected with zero conflicts, with one pair, with two equal values, or when the conflicting attribute still has a value.
- [ ] `needs_review`: valid, and keeps the attributes that did pass.
- [ ] Non-null attribute without evidence is rejected, and so is evidence for a null attribute.
- [ ] `multiple` of 0 or below is rejected. A cap with `participating=False` is rejected. A cap with `participating=None` is allowed.
- [ ] `to_gold` with null `seniority` returns `None`. It must not fall through to the ontology's `pari_passu` default.
- [ ] The §3.2 example round-trips through JSON once its evidence is given spans.

## Dependencies

**Blocked by:**

- [W0-01](W0-01-toolchain.md) Add mypy to the gates and add the project dependencies

**Blocks:**

- [W0-03](W0-03-run-traces.md) Write and read run traces under `runs/<run_id>/`
- [W0-04](W0-04-reading-contracts.md) Add the score, payout, fact sheet and reading contracts
- [W1-03](W1-03-extract-one-span.md) Extract a liquidation preference from one span with checked evidence
- [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files
- [W2-06](W2-06-load-company-data.md) Load a cap table or KPI sheet with exact errors

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
