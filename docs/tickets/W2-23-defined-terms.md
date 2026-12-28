# W2-23: Look up defined terms during extraction

**Status:** ready-for-agent

**What to build:** When a clause says "the Original Issue Price", the extractor finds where the document defines it and cites that definition.

## Files

- Create `src/tarot/slice/definitions.py`
- Modify `src/tarot/slice/extract.py`
- Create `tests/test_definitions.py`

## Read

From `docs/arhitecture.md`, read only: §3.2.

## Rules

- Look for the definition by its form first: the quoted term followed by "means", "shall mean" or "is defined as", or the term in quotes inside brackets. Use search only if that finds nothing.
- One lookup per term and document. No chains: a definition that refers to another term is quoted as it is.
- The value's evidence quote comes from the definition, with its own span.
- If two definitions give different values, return `conflict_detected` with both.

## Edge cases and failure states to test

- [ ] The issue price is stated only in a definitions section: extracted, with a quote from that section.
- [ ] Term used but never defined: the attribute stays null. It is not guessed.
- [ ] Two different definitions: `conflict_detected`.
- [ ] A definition in another document is never used.
- [ ] At most one extra model call per term.

## Dependencies

**Blocked by:**

- [W1-12](W1-12-quote-supports-value.md) Check that a quote supports its value

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
