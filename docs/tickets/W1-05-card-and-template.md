# W1-05: Build the fact sheet, card and template paragraph

**Status:** ready-for-agent

**What to build:** A scored clause becomes a card and a plain paragraph that is correct by construction. This paragraph is also the critic's fallback.

## Files

- Create `rules/card_mapping.yaml`: suits, rank step and limits, reversed threshold, version
- Create `src/tarot/slice/cards.py`: `card_for(domain, score, worse_than_benchmark)`, the only score-to-card code in the project
- Create `src/tarot/slice/explain.py`: `build_fact_sheet`, `render_template`
- Create `tests/test_cards.py` and `tests/test_explain.py`

## Read

From `docs/arhitecture.md`, read only: §3.3 (last two paragraphs) and §3.4.

## Rules

- Suit by domain: Economics is Pentacles, Control is Swords, Future is Wands.
- Rank: `max(1, min(10, math.ceil(score / 10)))`. Rank 1 is shown as "Ace".
- Orientation: `reversed` if `worse_than_benchmark` is true **or** `score >= 40`; otherwise `upright`.
- The YAML holds the values and the code holds the formula. Validate the file on load: exactly three domains, and known keys only.
- `render_template` uses plain Python formatting, with no new dependency. Every sentence is a `Claim` with its source, and `is_fallback` is true.
- Leave out a sentence when its attribute is null. Never write "no cap" unless the document says so; write that no cap was found.
- Educational wording only. Do not recommend signing, rejecting or negotiating.

## Edge cases and failure states to test

- [ ] `missing_evidence`, `conflict_detected` and `needs_review` clauses produce no card and no paragraph.
- [ ] The §3.3 example gives the 5 of Pentacles, reversed.
- [ ] Rank boundaries: 0 and 10 give Ace; 11 gives 2; 40 gives 4; 41 and 50 give 5; 51 gives 6; 90 gives 9; 91 and 100 give 10.
- [ ] Orientation: 39 and not worse is upright; 40 and not worse is reversed; 0 and worse is reversed.
- [ ] Each domain gives its suit. An unknown domain, and a score outside 0 to 100, raise.
- [ ] A benchmark clause (1x, non-participating) is upright.
- [ ] Null cap, dividends and issue price each drop their sentence, and the text never contains `None`.

## Dependencies

**Blocked by:**

- [W1-01](W1-01-rule-engine.md) Score a liquidation preference with the restricted rule engine
- [W1-02](W1-02-payout-single-series.md) Simulate the payout for one preferred series

**Blocks:**

- [W1-06](W1-06-critic.md) Verify a paragraph and fall back after three failures
- [W2-05](W2-05-draw-spread.md) Draw the three-card spread

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
