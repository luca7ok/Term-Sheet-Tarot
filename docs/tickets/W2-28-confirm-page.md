# W2-28: Ask the user for missing and doubtful values on one page

**Status:** ready-for-agent

**What to build:** After reading the document, the page shows one short form with only what is missing or in doubt. Doubtful values are shown beside their quotes or the page image.

## Files

- Modify `web/`: the form
- Modify `src/tarot/api/`: call `confirm_value` and `supply_deal_term`
- Modify `tests/test_api.py`; add web tests beside the component

## Read

From `docs/arhitecture.md`, read only: §1.2, and the User-Visible Output column of the §2.2 table.

## Rules

- Show a conflict with both quotes side by side. Do not preselect either one.
- Show an OCR doubt with both readings and the page image.
- Every field can be skipped. Say what will be left out if it is.
- After saving, show the new score and which values came from the user.
- If W2-06 has merged, also show its suggested column mapping for a one-click confirmation. This does not block the ticket.

## Edge cases and failure states to test

- [ ] Nothing missing or in doubt: the form does not appear.
- [ ] Skipping everything still gives a reading, with the gaps stated.
- [ ] A wrong value (letters in a number, a negative amount) is refused beside its field, and nothing is saved.
- [ ] A failed save keeps what the user typed.
- [ ] No page image: the form still works and says the image is not available.

## Dependencies

**Blocked by:**

- [W2-20](W2-20-confirm-value.md) Let the user confirm or correct a value
- [W2-21](W2-21-deal-numbers.md) Extract deal numbers and list what is missing
- [W2-24](W2-24-first-web-page.md) Show an upload and its risk table on a web page

**Blocks:**

- [W3-06](W3-06-demo-video.md) Record the demo video

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
