# W2-20: Let the user confirm or correct a value

**Status:** ready-for-agent

**What to build:** When a clause is in conflict or needs review, the user picks a value or types one. The choice is logged and the clause is scored again.

## Files

- Create `src/tarot/slice/confirm.py`
- Modify `src/tarot/schemas/extraction.py`: mark a value as user-supplied
- Modify `src/tarot/slice/explain.py` and `src/tarot/slice/verify.py`: say and check "supplied by you"
- Modify `src/tarot/mcp_server/server.py`: `confirm_value`
- Create `tests/test_confirm.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §6.2, and the Conflicting Evidence row of the §2.2 table.

## Rules

- Input: `run_id`, `clause_id`, the attribute and the chosen value.
- A value already found in the document keeps its quote. A typed value has no quote and is marked user-supplied.
- The trace gets a new record. The original values and spans are never changed or removed.
- The clause becomes `ok` only when every blocking attribute is settled. Then it is scored with the existing code.
- The risk table and the reading say which values came from the user.
- The tool changes state, so its annotations say so.
- Append the new tool names to the expected set in `test_tools_listed`. This is approved. Do not remove or weaken any assertion.

## Edge cases and failure states to test

- [ ] Conflict of 1x and 1.5x, user picks 1.5x: scored, and the quote for 1.5x is shown.
- [ ] User types 2x, which is not in the document: scored, marked user-supplied, no quote.
- [ ] Two conflicting attributes, one confirmed: still `conflict_detected`, no score.
- [ ] Rejected with nothing logged: an unknown attribute, a wrong type, a cap on a non-participating clause, a clause that is already `ok`, an unknown `run_id`.
- [ ] Confirming twice: the last choice is used and both are in the trace.
- [ ] A `missing_evidence` clause can be filled in by the user, and is marked user-supplied.

## Dependencies

**Blocked by:**

- [W1-12](W1-12-quote-supports-value.md) Check that a quote supports its value
- [W1-13](W1-13-conflict-rules.md) Fix the unnamed-series and seniority conflict rules
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces

**Blocks:**

- [W2-09](W2-09-payout-cap-table.md) Simulate payouts with a cap table
- [W2-13](W2-13-orchestrator-agent.md) Add the orchestrator agent
- [W2-28](W2-28-confirm-page.md) Ask the user for missing and doubtful values on one page

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
