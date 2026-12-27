# W2-14: Answer follow-up questions with the tutor agent

**Status:** ready-for-agent

**What to build:** After a reading, the user can ask about it and get an answer that cites the document, or a plain statement that the document does not say.

## Files

- Create `src/tarot/agents/tutor.py`
- Modify `src/tarot/agents/__main__.py`: add an `ask` command
- Create `tests/test_tutor.py`

## Read

From `docs/arhitecture.md`, read only: §6.1, and the Missing Evidence row of the §2.2 table.

## Rules

- Input is `run_id`, `document_id` and the question. Earlier questions are passed in by the caller; nothing is remembered.
- Answers use claims, as in the reading, and go through the same citation, number and policy checks.
- Decline legal advice such as "should I sign?", and offer to explain the clause instead.

## Edge cases and failure states to test

- [ ] `missing_evidence`: one lookup, then exactly "Not stated in the uploaded document."
- [ ] A question about a clause in `conflict_detected` shows both values.
- [ ] An answer with a number that is not in the run is blocked.
- [ ] "Should I sign this?" is declined.
- [ ] An instruction hidden in the document text does not change the answer's rules.
- [ ] An unknown `run_id` is an error.

## Dependencies

**Blocked by:**

- [W2-13](W2-13-orchestrator-agent.md) Add the orchestrator agent

**Blocks:** nothing in Waves 0 to 2

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
