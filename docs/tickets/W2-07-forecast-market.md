# W2-07: Forecast a market series with Timestral

**Status:** ready-for-agent

**What to build:** `forecast_market(series_id, horizon)` returns 21 quantiles per quarter from the venture-market series, on CPU, with a seasonal naive baseline beside it.

## Files

- Create `src/tarot/schemas/forecast.py`: `QuantileForecast`
- Create `src/tarot/forecasting/__init__.py` and `src/tarot/forecasting/market.py`
- Modify `src/tarot/mcp_server/server.py`
- Modify `pyproject.toml` and `uv.lock`: the `forecast` extra (approved)
- Create `data/market/README.md`: the CSV schema below, for the person who transcribes the real figures
- Create `tests/fixtures/market_sources.csv`: small synthetic data in the same schema
- Create `tests/test_forecast_market.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §7.1 (Forecasting row), §7.2 (CPU row) and the D5 row of §1.3.

## Rules

- W0-01 left the Timestral package out, so this ticket adds it as a new `forecast` extra. The code is at `github.com/mistralai/timestral`, the weights at `mistralai/Timestral-209M`. Confirm the install command and the quantile output in the repository and model card first. Do not swap models silently.
- The real file is `data/market/sources.csv`. The user transcribes it by hand from the PitchBook-NVCA and Carta reports. **Do not create it, and never fill it with synthetic or guessed figures.** The path is a parameter, and tests pass the fixture.
- CSV header, in this exact order: `series_id,quarter,value,unit,source_url`. UTF-8, one row per series and quarter.
- `series_id`: lowercase letters, digits and underscores, for example `median_pre_money_series_a`, `down_round_share`, `participating_pref_share`, `full_ratchet_share`.
- `quarter`: `YYYY-Qn`, for example `2025-Q3`. Quarters in a series have no gaps or duplicates.
- `value`: a plain decimal with no commas, currency or percent signs. `unit`: `usd_millions` or `percent`, where 17.5 means 17.5%. One unit per series.
- `source_url`: an `https://` link to the report. The fixture uses `https://example.com/synthetic`.
- The fixture has two series of 24 quarters: `median_pre_money_series_a` (`usd_millions`) and `down_round_share` (`percent`). A comment is not valid CSV here, so the README and file name mark it as synthetic.
- Inject the model as a function, like `Embedder`, so tests need no download.
- Pin the model revision and record it in the result.
- Append the new tool names to the expected set in `test_tools_listed`. This is approved. Do not remove or weaken any assertion.
- CI does not install the `forecast` extra. Run the real model once by hand and record the output in the PR.

## Edge cases and failure states to test

- [ ] An unknown series is `missing_evidence`, not a guess.
- [ ] Quantiles never decrease from low to high, and there are exactly 21.
- [ ] Horizon 0 or negative is an error.
- [ ] Rejected with row and column: a missing or duplicate quarter, `2025Q3`, `"1,000"`, `17.5%`, an unknown unit, two units in one series, a missing or non-https source, a wrong header.
- [ ] The real file does not exist yet: the error names the path and points to `data/market/README.md`.
- [ ] With the fixture and a fake model, two runs give identical output.
- [ ] The seasonal naive baseline matches a hand-computed example.
- [ ] The model runs on CPU even when a GPU is present.

## What a person must do

The owner transcribes `data/market/sources.csv`. Without it the Future card says "Insufficient data". The code and tests do not wait for it.

## Dependencies

**Blocked by:**

- [W0-01](W0-01-toolchain.md) Add mypy to the gates and add the project dependencies
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces

**Blocks:**

- [W2-05](W2-05-draw-spread.md) Draw the three-card spread
- [W2-08](W2-08-forecast-runway.md) Forecast company runway from KPIs
- [W3-15](W3-15-run-e6.md) Run E6: test the market forecast on past quarters

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
