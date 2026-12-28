# W2-27: Show the three cards and open the quote behind each claim

**Status:** ready-for-agent

**What to build:** The cards are dealt and turned over. Selecting a card opens its explanation, and selecting a claim highlights the exact quote in the document.

## Files

- Modify `web/`: the reading view
- Modify `src/tarot/api/`: return the reading, and the document text with spans
- Create web tests beside the components; modify `tests/test_api.py`

## Read

From `docs/arhitecture.md`, read only: §1.1, §3.4 and `DESIGN.md`.

## Rules

- Link a claim to its quote by the stored character range, never by searching for the text.
- Facts and narration look different, so nobody mistakes the fortune teller for the document.
- A user-supplied value says so where its quote would be.
- The risk table is always reachable from the reading.
- Use placeholder cards until W2-26 merges.
- Show "educational summary, not legal advice" on the page.

## Edge cases and failure states to test

- [ ] A sentence that occurs twice in the document highlights the cited one.
- [ ] A reversed card is shown upside down, and is also described in words.
- [ ] A position with "Insufficient data" shows its reason and no card.
- [ ] A paragraph that fell back to the fixed text is marked.
- [ ] Everything works by keyboard, and with reduced motion the cards appear without animation.
- [ ] A quote on an OCR page highlights the text, and offers the page image if there is one.

## Dependencies

**Blocked by:**

- [W2-13](W2-13-orchestrator-agent.md) Add the orchestrator agent
- [W2-24](W2-24-first-web-page.md) Show an upload and its risk table on a web page
- [W2-25](W2-25-design-prototypes.md) Prototype the tarot parlour and write `DESIGN.md`

**Blocks:**

- [W2-31](W2-31-night-sky.md) Try the night-sky view
- [W3-06](W3-06-demo-video.md) Record the demo video
- [W3-14](W3-14-run-user-study.md) Run the user study (E9)

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
