# W2-03: Expose `score_clause` and `simulate_payout` with run traces

**Status:** ready-for-agent

**What to build:** An MCP client can score a clause and simulate its payout using only `document_id`, `run_id` and `clause_id`. Every call is replayable from its trace.

## Files

- Modify `src/tarot/mcp_server/server.py`: the two new tools, and `query_graph`
- Modify `src/tarot/schemas/trace.py` or the run record: the document hash
- Modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §6.2.

## Rules

- The tools load the extracted clause from the run trace. They do not accept scores or attributes from the caller.
- New tools require `run_id`. Existing tools get an optional `run_id`; when it is given, the call is traced.
- Tool functions stay thin: load, call the existing function, trace, return the shared model.
- Add the runs folder to `Deps`.
- Append the new tool names to the expected set in `test_tools_listed`. This is approved. Do not remove or weaken any assertion.
- `query_graph` takes `document_id` and `run_id` and loads the clauses from the run. It no longer accepts clauses from the caller.
- Only `ok` clauses take part in pattern matching.
- A null cap means "not stated". The result says "no cap stated in the document", never "no cap".
- Each run stores the SHA-256 of the document text. If the stored document has changed since, every tool that uses the run returns an error that says so.

## Edge cases and failure states to test

- [ ] A clause in `missing_evidence`, `conflict_detected` or `needs_review` returns that status with no score. It is a normal result, not a crash.
- [ ] Unknown `run_id`, unknown `clause_id`, a `document_id` that does not match the run, and `run_id="../x"` are all errors.
- [ ] Two interleaved runs do not affect each other.
- [ ] Replaying a call from its logged input gives the same output.
- [ ] Existing calls without `run_id` still work.
- [ ] A document replaced after the run started: scoring that run is an error, and the old trace is unchanged.
- [ ] A participating clause with a null cap: the pattern text says the cap is not stated.

## Existing assertions that change (approved by the owner)

`query_graph` no longer takes `clauses`, so two tests in `tests/test_mcp_server.py` must call it differently. Only these two changes are approved.

| Test | Old | New |
| --- | --- | --- |
| `test_query_graph_matches_full_ratchet` | passes the clause in the call | writes the same clause to a run and passes `document_id` and `run_id`; the expected patterns and expansions stay the same |
| `test_query_graph_rejects_invalid_clause` | an invalid clause in the call is an error | an invalid clause in the run is an error |

## Dependencies

**Blocked by:**

- [W0-03](W0-03-run-traces.md) Write and read run traces under `runs/<run_id>/`
- [W1-01](W1-01-rule-engine.md) Score a liquidation preference with the restricted rule engine
- [W1-02](W1-02-payout-single-series.md) Simulate the payout for one preferred series
- [W1-08](W1-08-document-id-guard.md) Stop uploads from overwriting other documents

**Blocks:**

- [W2-04](W2-04-mcp-extract-classify.md) Expose `classify_instrument` and `extract_clauses`
- [W2-05](W2-05-draw-spread.md) Draw the three-card spread
- [W2-07](W2-07-forecast-market.md) Forecast a market series with Timestral
- [W2-09](W2-09-payout-cap-table.md) Simulate payouts with a cap table
- [W2-11](W2-11-search-precedents.md) Expose `search_precedents`
- [W2-20](W2-20-confirm-value.md) Let the user confirm or correct a value
- [W2-21](W2-21-deal-numbers.md) Extract deal numbers and list what is missing
- [W2-22](W2-22-delete-document.md) Delete a user's document and everything made from it

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened beyond the approved changes above
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
