# W2-14: Answer follow-up questions with the tutor agent

**Status:** ready-for-agent

**What to build:** The user can ask about an extracted document or a finished reading and get an answer that cites the document, or a plain statement that the document does not say.

## Files

- Create `src/tarot/agents/tutor.py`
- Create `src/tarot/agents/__init__.py` and `src/tarot/agents/__main__.py` with an `ask` command. If W2-13 has merged first, modify `__main__.py` instead
- Create `tests/test_tutor.py`

## Read

From `docs/arhitecture.md`, read only: §6.1, and the Missing Evidence row of the §2.2 table.

## Rules

- Input is `run_id`, `document_id` and the question. Earlier questions are passed in by the caller; nothing is remembered.
- Answers use claims, as in the reading, and go through the same citation, number and policy checks.
- Decline legal advice such as "should I sign?", and offer to explain the clause instead.
- If the run has a spread, questions about the cards use it. If it has none, say that there is no reading yet.
- PydanticAI 2 is installed. Check its documentation for the agent and test-model APIs.
- A run that holds only the ingestion and extraction steps is enough to ask about. W3-07 and W3-09 use this to answer G2 questions without a full reading.
- This ticket is not on the cut list, because two agreed tests need it.

## Edge cases and failure states to test

- [ ] `missing_evidence`: one lookup, then exactly "Not stated in the uploaded document."
- [ ] A question about a clause in `conflict_detected` shows both values.
- [ ] An answer with a number that is not in the run is blocked.
- [ ] "Should I sign this?" is declined.
- [ ] An instruction hidden in the document text does not change the answer's rules.
- [ ] An unknown `run_id` is an error.
- [ ] A question on a run without a spread is answered from the clauses and the document.

## Dependencies

**Blocked by:**

- [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files
- [W2-04](W2-04-mcp-extract-classify.md) Expose `classify_instrument` and `extract_clauses`

**Blocks:**

- [W2-30](W2-30-follow-up-page.md) Ask follow-up questions on the page
- [W3-07](W3-07-unanswerable-test.md) Test that the system admits when the answer is not there
- [W3-09](W3-09-llm-judge.md) Grade G2 answers with a judge model that people have checked

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
