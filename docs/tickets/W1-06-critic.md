# W1-06: Verify a paragraph and fall back after three failures

**Status:** ready-for-agent

**What to build:** No paragraph reaches the user unless it passes every check. After three failed regenerations the user gets the template paragraph, marked as a fallback.

## Files

- Create `src/tarot/slice/verify.py`: `verify_paragraph`, `compose_verified`
- Create `tests/test_verify.py`

## Read

From `docs/arhitecture.md`, read only: §3.5, and the Failed Check (Critic Verifier) row of the §2.2 table.

## Rules

- Run the six §3.5 checks in order: citation, evidence, number, polarity, card, policy. Checks 1 to 5 are plain code.
- Check 6 takes a policy function as an argument. W1-09 supplies the real one. If no function is given, raise; do not treat it as a pass.
- Numbers: compare parsed values, so `1.5x` and `1.5` match. Also catch spelled-out multiples such as "two times".
- Polarity: a phrase table per attribute, for example "non-participating" against `participating=true`.
- `compose_verified` takes a compose function. It makes one attempt plus at most 3 regenerations, each given the named failure, then uses `render_template`.

## Edge cases and failure states to test

- [ ] One planted error per check, each caught with the right check name: missing citation, altered quote, wrong number, flipped polarity, wrong card or orientation, legal advice.
- [ ] Regeneration boundary: passing on the 3rd regeneration returns the model's text with `is_fallback=False`. Failing it returns the template with `is_fallback=True` after exactly 4 compose calls.
- [ ] The template paragraph passes checks 1 to 5 for every fact sheet in the test set.
- [ ] The named failure from attempt N appears in the input of attempt N+1.
- [ ] A policy function that raises is not treated as a pass.

## Dependencies

**Blocked by:**

- [W1-05](W1-05-card-and-template.md) Build the fact sheet, card and template paragraph

**Blocks:**

- [W1-07](W1-07-slice-cli.md) Run the liquidation preference slice end to end
- [W2-12](W2-12-mcp-reading-tools.md) Compose and verify the full reading over MCP

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
