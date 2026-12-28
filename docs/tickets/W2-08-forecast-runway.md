# W2-08: Forecast company runway from KPIs

**Status:** ready-for-agent

**What to build:** `forecast_runway(company_id, horizon)` returns cash and revenue quantiles and the months of runway. With under 12 months of KPIs it says so and the reading uses the market forecast only.

## Files

- Create `src/tarot/forecasting/runway.py`
- Modify `src/tarot/schemas/forecast.py`: add `RunwayForecast`
- Modify `src/tarot/mcp_server/server.py`
- Create `tests/test_forecast_runway.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §1.2, §3.7, and the Missing Evidence row of the §2.2 table.

## Rules

- Reuse the model function from W2-07.
- Runway is the first forecast month where median cash is 0 or below. If that does not happen, report "beyond the horizon", not a number.
- Under 12 months: do not call the model. Return `missing_evidence` with the reason "Market-only forecast (insufficient KPI history)."
- No covariates argument. Deck covariates were dropped under §9.
- Append the new tool names to the expected set in `test_tools_listed`. This is approved. Do not remove or weaken any assertion.
- The horizon is 24 months for the Future card (W2-05).
- The orchestrator uses this tool when the server lists it, so W2-13 does not wait for this ticket. If W2-13 has merged, add the 12-month test there.
- This ticket is on the cut list.

## Edge cases and failure states to test

- [ ] KPI boundary: 11 months gives the fallback with zero model calls; 12 months runs the forecast.
- [ ] 0 months, and an unknown `company_id`, are handled separately: the first is the fallback, the second is an error.
- [ ] Cash never runs out: "beyond the horizon".
- [ ] Cash already 0 in the last known month: runway is 0.
- [ ] Cash hits exactly 0 in month N: runway is N.

## Dependencies

**Blocked by:**

- [W2-06](W2-06-load-company-data.md) Load a cap table or KPI sheet with exact errors
- [W2-07](W2-07-forecast-market.md) Forecast a market series with Timestral

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
