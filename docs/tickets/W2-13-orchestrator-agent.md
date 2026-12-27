# W2-13: Add the orchestrator agent

**Status:** ready-for-agent

**What to build:** One request with a document and optional company files gives a complete reading. The agent chooses the tools, and the §2.2 failure paths hold whatever it chooses.

## Files

- Create `src/tarot/agents/__init__.py`, `src/tarot/agents/orchestrator.py` and `src/tarot/agents/__main__.py`
- Create `tests/test_orchestrator.py`

## Read

From `docs/arhitecture.md`, read only: §6.1 and §2.1 (diagram).

## Rules

- PydanticAI v1 is `[Unverified]`. Check its current documentation for the agent, MCP client and test-model APIs.
- The agent calls the MCP tools. It does not import the tool functions.
- The agent picks tools; it never writes scores, numbers or card names into the reading.
- Set a limit on tool calls. Reaching it is an error, not a partial reading shown as complete.
- The extraction and composer "agents" of §6.1 are already tools from W2-04 and W2-12. Do not wrap them again.

## Edge cases and failure states to test

- [ ] Term sheet only: no `forecast_runway` call, and the reading is complete.
- [ ] KPI history of 11 months gives a market-only reading; 12 months calls `forecast_runway`.
- [ ] `conflict_detected`: the output asks the user which source governs, and that clause is not scored.
- [ ] `missing_evidence` and `needs_review` appear in the risk table.
- [ ] A SAFE or unsupported document gives a clause list only.
- [ ] A quarantined upload stops the run with the reason.
- [ ] Tests use a scripted model. No GPU or network.

## Dependencies

**Blocked by:**

- [W2-04](W2-04-mcp-extract-classify.md) Expose `classify_instrument` and `extract_clauses`
- [W2-08](W2-08-forecast-runway.md) Forecast company runway from KPIs
- [W2-11](W2-11-search-precedents.md) Expose `search_precedents`
- [W2-12](W2-12-mcp-reading-tools.md) Compose and verify the full reading over MCP

**Blocks:**

- [W2-14](W2-14-tutor-agent.md) Answer follow-up questions with the tutor agent

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
