# W2-25: Prototype the tarot parlour and write `DESIGN.md`

**Status:** ready-for-agent

**What to build:** The owner sees two or three versions of the look, picks one, and `DESIGN.md` records it for every later page.

## Files

- Create prototypes in a folder outside the repo, or on a branch that is not merged
- Create `DESIGN.md`

## Read

From `docs/arhitecture.md`, read only: §1.1.

## Rules

- The look is a classic film tarot parlour: candlelight, a dark wooden table, deep red velvet, brass, drifting smoke, a crystal ball, worn card backs.
- The reader is a presence, not a character: hands dealing cards, candle flicker, text that appears as if spoken. No generated face.
- The term sheet is a clean paper page on the table. The risk table is plain and readable.
- Prototypes use made-up data and must be clearly different from each other, not three colours of one layout.
- `DESIGN.md` fixes colours, type, spacing, card layout, motion, lighting, reduced motion and readability rules. Give exact values.
- `DESIGN.md` describes the chosen look only.

## Edge cases and failure states to test

- [ ] Each prototype shows a card face down, face up and reversed, a risk table row, and a conflict.
- [ ] Text contrast in `DESIGN.md` meets WCAG 2.2 AA, with the measured ratios listed.
- [ ] With reduced motion on, nothing moves by itself and no information is lost.
- [ ] A long clause quote and a "Needs review" row still fit.

## What a person must do

The owner picks one prototype. Stop and wait for that choice before writing `DESIGN.md`.

## Dependencies

**Blocked by:** none, can start now

**Blocks:**

- [W2-26](W2-26-card-art.md) Create the card art
- [W2-27](W2-27-reading-page.md) Show the three cards and open the quote behind each claim

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
