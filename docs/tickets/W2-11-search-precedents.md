# W2-11: Expose `search_precedents`

**Status:** ready-for-agent

**What to build:** Given a clause, a client gets similar clauses from EDGAR filings with their exact spans, and how many filings they came from.

## Files

- Create `src/tarot/retrieval/precedents.py`
- Modify `src/tarot/mcp_server/server.py`
- Create `tests/test_precedents.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §5, "Retrieval pipeline" bullet, and §6.2.

## Rules

- Two stages: choose the filings, then the best passage in each.
- Search EDGAR filings only. Never return another user's upload.
- Leave out the document the clause came from.
- Report counts ("6 of the 20 filings searched"). Do not claim a market frequency.
- Append the new tool names to the expected set in `test_tools_listed`. This is approved. Do not remove or weaken any assertion.

## Edge cases and failure states to test

- [ ] No precedent found: `missing_evidence`, with an empty list.
- [ ] A stored upload with identical text is never returned.
- [ ] The source document is never returned.
- [ ] At most one passage per filing.
- [ ] Every returned span matches the stored text.

## Dependencies

**Blocked by:**

- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces
- [W2-10](W2-10-hybrid-rerank.md) Add hybrid search and reranking

**Blocks:**

- [W2-13](W2-13-orchestrator-agent.md) Add the orchestrator agent

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
