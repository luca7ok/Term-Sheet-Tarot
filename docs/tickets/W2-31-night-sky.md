# W2-31: Try the night-sky view

**Status:** ready-for-agent

**What to build:** When the reading is ready, the view rises from the table into a night sky where the three cards hang among constellations in a turning ring.

## Files

- Modify `web/`: one optional layer

## Read

From `docs/arhitecture.md`, read only: §1.1 and `DESIGN.md`.

## Rules

- This is a one-day trial and the first thing to be cut.
- The parlour works without it. One switch turns it off.
- Use our own artwork only.
- Keep it only if it is smooth on the recording machine. Otherwise delete the code; do not leave it switched off.

## Edge cases and failure states to test

- [ ] With reduced motion, the user goes straight to the cards.
- [ ] Selecting a card opens the same explanation and quotes as W2-27.
- [ ] A device without WebGL gets the parlour view.

## What a person must do

The owner watches the trial and decides whether it stays.

## Dependencies

**Blocked by:**

- [W2-27](W2-27-reading-page.md) Show the three cards and open the quote behind each claim

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
