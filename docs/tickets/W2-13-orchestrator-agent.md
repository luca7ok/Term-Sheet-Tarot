# W2-13: Add the orchestrator agent

**Status:** ready-for-agent

**What to build:** One request with a document and optional company files gives a complete reading. The agent chooses the tools, and the §2.2 failure paths hold whatever it chooses.

## Files

- Create `src/tarot/agents/orchestrator.py`
- Modify `src/tarot/agents/__main__.py`: add the reading command. If W2-14 has not merged yet, create it and `src/tarot/agents/__init__.py`
- Create `tests/test_orchestrator.py`

## Read

From `docs/arhitecture.md`, read only: §6.1, §6.2 and §2.1 (diagram).

## Rules

- The installed version is PydanticAI 2. Check its documentation for the agent, MCP client and test-model APIs.
- The agent calls the MCP tools. It does not import the tool functions.
- The agent picks tools; it never writes scores, numbers or card names into the reading.
- Set a limit on tool calls. Reaching it is an error, not a partial reading shown as complete.
- The extraction and composer "agents" of §6.1 are already tools from W2-04 and W2-12. Do not wrap them again.
- Use the tools the server lists. Runway, cap table and precedent tools are optional, so this ticket does not wait for W2-06, W2-08, W2-09 or W2-11.
- Return the list of missing values from W2-21 with the reading.

## Edge cases and failure states to test

- [ ] Term sheet only: no `forecast_runway` call, and the reading is complete.
- [ ] KPI history of 11 months gives a market-only reading. 12 months calls `forecast_runway` if it is listed.
- [ ] `forecast_runway`, `load_company_data` and `search_precedents` not listed: the reading is complete, and says what was left out.
- [ ] `conflict_detected`: the output asks the user which source governs, and that clause is not scored. After `confirm_value` it is scored, and the cards are drawn again.
- [ ] `missing_evidence` and `needs_review` appear in the risk table.
- [ ] A SAFE or unsupported document gives a clause list only.
- [ ] A quarantined upload stops the run with the reason.
- [ ] Tests use a scripted model. No GPU or network.

## Dependencies

**Blocked by:**

- [W2-04](W2-04-mcp-extract-classify.md) Expose `classify_instrument` and `extract_clauses`
- [W2-12](W2-12-mcp-reading-tools.md) Compose and verify the full reading over MCP
- [W2-20](W2-20-confirm-value.md) Let the user confirm or correct a value
- [W2-21](W2-21-deal-numbers.md) Extract deal numbers and list what is missing

**Blocks:**

- [W2-27](W2-27-reading-page.md) Show the three cards and open the quote behind each claim
- [W3-11](W3-11-run-e4.md) Run E4: the agent against a fixed pipeline

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
