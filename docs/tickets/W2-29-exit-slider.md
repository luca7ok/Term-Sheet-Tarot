# W2-29: Change the exit value and watch the payout

**Status:** ready-for-agent

**What to build:** The user moves a slider for the exit value and the payout chart changes at once.

## Files

- Modify `web/`: the slider and chart
- Modify `src/tarot/api/`: a payout endpoint
- Modify `tests/test_api.py`; add web tests beside the component

## Read

From `docs/arhitecture.md`, read only: §3.3 ("Payout simulation") and `DESIGN.md` if it exists.

## Rules

- Use the existing single-series payout from W1-02. The browser never recalculates a payout; it asks the API.
- Invested amount and ownership come from W2-21. Without them, show what is missing instead of the chart.
- No starting exit value is presented as a prediction. Label it "choose an exit value".
- Show no probability.
- Also show the payout under the benchmark terms, so the difference is visible.
- If W2-09 has merged and a cap table was loaded, show the payout per holder. This does not block the ticket.

## Edge cases and failure states to test

- [ ] The payouts shown add up to the exit value at both ends of the slider and at the conversion point.
- [ ] Fast movement: the last position wins, even if replies arrive out of order.
- [ ] Exit value 0 works.
- [ ] An invalid value sent straight to the API is refused.
- [ ] The slider works by keyboard, and the numbers are also shown in a table.

## Dependencies

**Blocked by:**

- [W2-21](W2-21-deal-numbers.md) Extract deal numbers and list what is missing
- [W2-24](W2-24-first-web-page.md) Show an upload and its risk table on a web page

**Blocks:**

- [W3-06](W3-06-demo-video.md) Record the demo video

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
