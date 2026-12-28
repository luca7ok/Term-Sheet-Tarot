# W1-12: Check that a quote supports its value

**Status:** ready-for-agent

**What to build:** A quote that is really in the document but says something else no longer passes. "one times" with a value of 3 becomes `needs_review` instead of a scored clause.

## Files

- Modify `src/tarot/slice/extract.py`: check each value against its quote after the verbatim check
- Create `tests/test_quote_support.py`

## Read

From `docs/arhitecture.md`, read only: §3.2, and the Failed Check (Schema / Extraction) row of the §2.2 table.

## Rules

- The check is plain Python. No model call.
- Numbers: the value must equal **the number that belongs to that attribute**. A matching number somewhere else in the quote is not enough. Cover the forms in the G1 filings: `1.5x`, `1.5 times`, `one and one-half times`, `one (1) times`, `$1.00`, `100%` for a multiple of 1.
- Decide which attribute a number belongs to from the words around it. `1.5x`, `times` or `100% of` the issue price: the multiple. A limit, such as `up to`, `not more than` or `maximum`: the cap. A currency amount per share: the issue price.
- The same number written twice, as in `one (1) times`, is one number.
- If the quote holds different numbers and code cannot tell which one belongs to the attribute, the result is `needs_review`.
- Participation: the polarity of the quote matches the value. "shall not participate further" with `participating=true` fails.
- Enumerated values (seniority, dividends): the quote contains a phrase from that value's list. A quote with a phrase of a different value fails.
- A failed check uses the existing single retry, with the reason in the retry message. A second failure is `needs_review`.
- When no rule can decide, the result is `needs_review`, not `ok`.
- Reuse the number and phrase helpers in `src/tarot/slice/verify.py`; move them to a shared module if importing them would create a cycle.
- Expose the check by attribute name, so W2-01, W2-02 and W2-21 can add their attributes.

## Edge cases and failure states to test

- [ ] "one times the Original Issue Price" with 1.0 passes, and with 3.0 fails.
- [ ] "shall not participate further" with `true` fails, and with `false` passes.
- [ ] "one times the Original Issue Price, up to three times": `multiple=3` fails. `multiple=1` with `participation_cap_multiple=3` passes.
- [ ] "1.5 times the Original Issue Price of $2.00": `multiple=1.5` passes and `multiple=2` fails; `original_issue_price=2.00` passes and `1.5` fails.
- [ ] "one or two times, as the case may be": `needs_review` for a multiple of 1 and of 2, because code cannot tell.
- [ ] First reply unsupported, second supported: `ok`. Both unsupported: `needs_review`, no score and no card.
- [ ] A null attribute needs no quote and is not checked.
- [ ] Every G1 liquidation preference value whose span states it is accepted. List any that are rejected in the PR; do not loosen the check to hide them.
- [ ] All existing extraction tests pass unchanged.

## Dependencies

**Blocked by:**

- [W1-03](W1-03-extract-one-span.md) Extract a liquidation preference from one span with checked evidence

**Blocks:**

- [W1-16](W1-16-ocr-second-reader.md) Re-read key OCR numbers with a second engine
- [W2-01](W2-01-rules-anti-dilution-board.md) Extract and score anti-dilution and board composition
- [W2-20](W2-20-confirm-value.md) Let the user confirm or correct a value
- [W2-21](W2-21-deal-numbers.md) Extract deal numbers and list what is missing
- [W2-23](W2-23-defined-terms.md) Look up defined terms during extraction

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
