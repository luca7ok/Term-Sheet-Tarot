# W2-21: Extract deal numbers and list what is missing

**Status:** ready-for-agent

**What to build:** The system reads the company name, round, series, invested amount, valuation, share price and share counts from the term sheet, each with its quote. It returns one list of what is missing for the user to fill in.

## Files

- Create `src/tarot/schemas/deal.py`: `DealTerms`
- Create `src/tarot/slice/deal.py`
- Modify `src/tarot/mcp_server/server.py`: `extract_deal_terms` and `supply_deal_term`
- Create `tests/test_deal.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §1.2, §3.2 and §3.3 ("Payout simulation" and the paragraph after it).

## Rules

- Same path as a clause: JSON schema, verbatim quote, the W1-12 value check, one retry, then `needs_review`.
- Pre-money and post-money are separate fields. If the text says only "valuation", the field is `needs_review`.
- Ownership is computed in Python: invested divided by post-money, where post-money is stated or is pre-money plus invested. A model never computes it.
- If stated numbers disagree (pre-money plus invested is not post-money), return `conflict_detected` with both. Allow only rounding in the last stated digit.
- **Key numbers from an OCR page are `needs_review` until W1-16 merges.** Use the function W1-15 adds. If W1-15 has not merged, scanned pages are still rejected and there is nothing to do.
- The exit value is never extracted or guessed. The user always sets it.
- A value the user skips stays "not stated". It blocks only the results that need it.
- `supply_deal_term` logs a typed value as user-supplied, like `confirm_value`.
- Append the new tool names to the expected set in `test_tools_listed`. This is approved. Do not remove or weaken any assertion.

## Edge cases and failure states to test

- [ ] A full term sheet gives every field with a quote, and an empty missing list.
- [ ] No valuation: it is in the missing list, ownership is not computed, and the payout says why it was skipped.
- [ ] "$5 million", "$5,000,000" and "US$5.0M" give the same amount.
- [ ] Pre-money 8M, invested 2M, post-money 11M: `conflict_detected`.
- [ ] Pre-money 8M and invested 2M: ownership is exactly 20%.
- [ ] A user-supplied value is marked in the trace and in the result.
- [ ] A currency other than US dollars is shown as stated, never converted.

## Dependencies

**Blocked by:**

- [W1-12](W1-12-quote-supports-value.md) Check that a quote supports its value
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces

**Blocks:**

- [W2-13](W2-13-orchestrator-agent.md) Add the orchestrator agent
- [W2-28](W2-28-confirm-page.md) Ask the user for missing and doubtful values on one page
- [W2-29](W2-29-exit-slider.md) Change the exit value and watch the payout

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
