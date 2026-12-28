# W3-15: Run E6: test the market forecast on past quarters

**Status:** ready-for-agent

**What to build:** The report shows whether Timestral forecasts the venture market better than a simple seasonal forecast.

## Files

- Create `data/golden/g6_market/README.md` and `data/golden/g6_market/split.json`: the held-out quarters of each series
- Create `src/tarot/forecasting/backtest.py`: the rolling backtest, MASE and CRPS
- Create `configs/e6_*.yaml`
- Modify `eval/run.py`: register E6
- Create `experiments/e6/`: results and a short report
- Create `tests/test_e6.py`

## Read

From `docs/arhitecture.md`, read only: §1.3 (D5 row), §4.2 (G6 row), §8.1 (E6 row), §8.2 (`G6-test` row) and §8.3.

## Rules

- **Data (G6):** the last 4 to 6 quarters of every series in `data/market/sources.csv`. Fix the number for each series in `split.json` before the first run.
- Rolling origin: forecast each held-out quarter from the quarters before it only. The model never sees a later value.
- Baseline: the seasonal naive forecast from W2-07. Proposed: Timestral-209M. No other model is compared.
- Metrics: MASE and CRPS. MASE is scaled on the training quarters with a season of 4. CRPS is computed from the 21 quantiles; give the baseline quantiles from its own past errors, and describe how.
- Report every series on its own as well as the mean. State how many series and quarters there are.
- `ci_95` resamples series, not quarters, because quarters of one series are related.
- The Future card uses `down_round_share`, so report that series first, also if the result is bad.
- Tests use the W2-07 fixture. Never report fixture results as findings.
- `data/golden/**` is protected. Ask the owner before adding files.
- Write results in the §8.3 format, with `ci_95`, `n_cases` and `case_ids_hash`.

## Edge cases and failure states to test

- [ ] Changing a held-out value does not change any forecast made for an earlier quarter.
- [ ] MASE and CRPS match an example worked out by hand.
- [ ] A perfect forecast gives a CRPS of 0.
- [ ] A series that never changes has a MASE scale of 0: report "not defined", not infinity.
- [ ] A series too short for the split is listed as left out, with the reason.
- [ ] `sources.csv` missing: a clear error, and no result file.

## What a person must do

**A person transcribes 10 to 15 series** into `data/market/sources.csv` from the public PitchBook-NVCA and Carta reports, with a source link for each figure. The format is in W2-07. A second person checks a sample against the reports. This can start now. The Future card needs `down_round_share`, so do that series first.

## Dependencies

**Blocked by:**

- [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it
- [W2-07](W2-07-forecast-market.md) Forecast a market series with Timestral

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
