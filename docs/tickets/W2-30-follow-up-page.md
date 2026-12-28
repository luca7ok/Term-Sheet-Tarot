# W2-30: Ask follow-up questions on the page

**Status:** ready-for-agent

**What to build:** After the reading, the user types a question and gets an answer with a link to its quote.

## Files

- Modify `web/`: the question box
- Modify `src/tarot/api/`: call the tutor
- Modify `tests/test_api.py`; add web tests beside the component

## Read

From `docs/arhitecture.md`, read only: §1.1, and the Missing Evidence row of the §2.2 table.

## Rules

- The page keeps earlier questions and sends them with each request. The server stores no conversation.
- A cited quote opens the document in the same way as in W2-27.
- Show the refusal texts exactly as the tutor returns them.

## Edge cases and failure states to test

- [ ] "Not stated in the uploaded document." appears unchanged, without a citation.
- [ ] "Should I sign this?" shows the refusal and the offer to explain the clause.
- [ ] A blocked answer shows a clear message, never the blocked text.
- [ ] A very long question is refused with the limit.

## Dependencies

**Blocked by:**

- [W2-14](W2-14-tutor-agent.md) Answer follow-up questions with the tutor agent
- [W2-24](W2-24-first-web-page.md) Show an upload and its risk table on a web page

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
