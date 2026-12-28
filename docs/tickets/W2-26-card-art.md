# W2-26: Create the card art

**Status:** ready-for-agent

**What to build:** All 30 cards, three suits with ranks 1 to 10, have an image in one consistent style.

## Files

- Create the images in `web/public/cards/`
- Create `web/public/cards/README.md`: model, revision, licence, settings and prompts
- Create `tests/test_card_art.py`

## Read

From `docs/arhitecture.md`, read only: §7.1 (Card art row) and `DESIGN.md`.

## Rules

- Generate offline with `FLUX 3 Image Klein`. It is `[Unverified]`: read its model card and licence first.
- No text inside the images. The page adds the rank and title.
- Reversed cards are the same image, turned by the page.
- Keep the files small enough for the page to load quickly, and record the total size in the README.
- This does not block the reading page or the video. Placeholder cards are fine until it is done.

## Edge cases and failure states to test

- [ ] The test finds exactly one image for every card in `rules/card_mapping.yaml`, all the same size, with no extra files.

## What a person must do

A person looks at all 30 images and rejects any with text, a real person's likeness, or a style that does not match.

## Dependencies

**Blocked by:**

- [W2-25](W2-25-design-prototypes.md) Prototype the tarot parlour and write `DESIGN.md`

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
