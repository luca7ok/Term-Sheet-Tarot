# W2-12: Compose and verify the full reading over MCP

**Status:** ready-for-agent

**What to build:** A client can turn a spread into three verified paragraphs with `compose_reading`, `verify_reading` and `check_policy`. Each paragraph has facts from templates and, clearly separate, a short narration in the fortune teller's voice.

## Files

- Create `src/tarot/slice/compose.py`: the narration composer and its check
- Modify `src/tarot/slice/explain.py`: template sentences for the other clause types and the Future card
- Modify `src/tarot/slice/verify.py`: polarity phrases for the other clause types
- Modify `src/tarot/mcp_server/server.py`
- Create `tests/test_compose.py`; modify `tests/test_mcp_server.py`

## Read

From `docs/arhitecture.md`, read only: §3.4 and §3.5.

## Rules

- **Facts** are template sentences filled by code. They go through the six checks. A model never writes or rewords them.
- **Narration** is written by the model, which sees only the suit, rank and orientation of the card. It gets no clause, number, quote or document text.
- Code puts the facts between the lines of narration. The two are separate fields in the result, so the page can show them differently.
- Reject narration that contains a number in digits or words, a term from the deny list, another card's name, or that fails `check_policy`. The card's own rank and title are added by code, not by the model.
- The deny list is a file in `rules/`. It covers deal topics, such as investor, founder, board, control, vote, share, preference, dilution, sale and exit, with their plurals.
- After three failed regenerations, use a fixed narration for that suit and orientation, and mark it. The facts are not affected.
- Use `compose_verified` from W1-06 with the real `check_policy` from W1-09.
- Each card is composed and verified separately, so one fallback does not affect the other two.
- `compose_reading` returns verified paragraphs only.
- Append the new tool names to the expected set in `test_tools_listed`. This is approved. Do not remove or weaken any assertion.

## Edge cases and failure states to test

- [ ] "Insufficient data" positions get a fixed sentence and no model call.
- [ ] `missing_evidence`, `conflict_detected` and `needs_review` clauses are never described as if they had a value.
- [ ] KPI history under 12 months: the Future text includes "Market-only forecast (insufficient KPI history)."
- [ ] One card's narration failing 4 times falls back alone, and is marked. Its facts still appear.
- [ ] Rejected narration: "founders keep control of the board", "twice the price", "3 cups", another card's name. Accepted: "the candle burns low over a restless sea".
- [ ] The composer prompt contains no text from the document.
- [ ] One planted error per clause type for the number and polarity checks is caught.
- [ ] Policy service down: no model text is shown.

## Dependencies

**Blocked by:**

- [W1-06](W1-06-critic.md) Verify a paragraph and fall back after three failures
- [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files
- [W2-05](W2-05-draw-spread.md) Draw the three-card spread

**Blocks:**

- [W2-13](W2-13-orchestrator-agent.md) Add the orchestrator agent
- [W2-17](W2-17-composer-training-export.md) Export narration prompts for LoRA B
- [W3-04](W3-04-run-e0-ocr-critic.md) Run E0, the OCR check and the critic test

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
