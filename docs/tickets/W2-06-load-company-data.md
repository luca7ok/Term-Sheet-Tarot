# W2-06: Load a cap table or KPI sheet with exact errors

**Status:** ready-for-agent

**What to build:** A user uploads a cap table or KPI sheet (XLSX or CSV). It is either stored exactly as given, or rejected with every bad row and column listed.

## Files

- Create `src/tarot/schemas/company.py`: `CapTable`, `KpiSeries`
- Create `src/tarot/ingest/company.py`: `load_company_data`
- Create `data/templates/cap_table.csv` and `data/templates/kpi.csv`
- Modify `src/tarot/mcp_server/server.py`
- Create `tests/test_company.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §1.2, and the Failed Check (Schema / Extraction) row of the §2.2 table.

## Rules

- KPI columns: `month` (YYYY-MM), `revenue`, `burn`, `cash`. Cap table columns: `holder`, `share_class`, `shares`, `invested`, `liquidation_multiple`, `participating`, `participation_cap_multiple`, `seniority_rank`.
- Never coerce: `"1,000"`, `"$5"`, `"n/a"` and blank cells are errors with a row and column. Report all errors, not only the first.
- KPI months must be unique, ordered and without gaps.
- A valid series under 12 months loads normally and is flagged as too short to forecast. It is not an error.
- Store in SQLite under an explicit `company_id`. Reuse the upload folder check from `ingest_document`.
- Read XLSX values, not formulas; a formula without a stored value is an error.
- Append the new tool names to the expected set in `test_tools_listed`. This is approved. Do not remove or weaken any assertion.
- If column names differ from the template, return a suggested mapping with the errors and store nothing. Load only when the caller sends the mapping back. Only names can be mapped; cell values are never changed.
- Once W2-22 has merged, add this data to its deletion function.

## Edge cases and failure states to test

- [ ] Rejected with the exact row and column, and nothing stored: missing column, extra column, text in a number cell, negative shares, duplicate month, missing month, bad date.
- [ ] Two bad cells give two errors.
- [ ] KPI length boundary: 11 months loads and is flagged; 12 months loads and is not.
- [ ] The same data as CSV and XLSX gives equal models.
- [ ] Path outside the upload folder is rejected.
- [ ] "Shareholder" instead of `holder`: rejected with a suggestion. With the confirmed mapping the same file loads.
- [ ] A mapping that sends two columns to one name, or names a column that is not in the file, is refused.
- [ ] A confirmed mapping does not make `"$5"` or `"n/a"` valid.

## Dependencies

**Blocked by:**

- [W0-02](W0-02-clause-contracts.md) Add the extracted-clause and failure-state contracts
- [W1-08](W1-08-document-id-guard.md) Stop uploads from overwriting other documents

**Blocks:**

- [W2-08](W2-08-forecast-runway.md) Forecast company runway from KPIs
- [W2-09](W2-09-payout-cap-table.md) Simulate payouts with a cap table

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
