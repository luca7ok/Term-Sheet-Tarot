# Term Sheet Tarot — Project Instructions

@AGENTS.md

## Commands
- Test: `pytest` (single file: `pytest tests/test_<name>.py`)
- Lint & format: `ruff check .` / `ruff format --check .`
- Typecheck: `mypy src/`
- Eval harness: `python -m eval.run --exp-id <ID> --dataset-version <VER> --corpus-snapshot <SNAP> --baseline <YAML> --proposed <YAML> --out experiments/<ID>/results.json`

## Architecture & Pointers
- Full spec: `docs/arhitecture.md` — **never read the whole file**; read only the section referenced by your ticket.
- Any work on the web page: read `DESIGN.md` first. W2-25 creates it.

## Hard Architectural Invariants (Never Violate)
1. **LLM reads, deterministic code judges.** An LLM extracts attributes, picks tools, words follow-up answers that the critic checks, and writes card narration that carries no facts. Python computes every score, payout, card, forecast input and check, and templates state every fact in a reading.
2. **No raw `eval()`.** Rule-engine conditions (`rules/*.yaml`) must run through a restricted AST whitelist (`and`/`or`/`not`, comparisons, `is not None`), with explicit guards for nullable attributes.
3. **Single source of truth for contracts.** Shared Pydantic v2 models in `src/tarot/schemas/` govern the agents, the stateless MCP server, the web API and SQLite/trace storage (`runs/<run_id>/`).
4. **Stateless tools.** Every MCP tool takes explicit handles (`document_id`, `run_id`) and loads clause values from the run. A caller supplies a value only through `confirm_value` or a deal-number input, and it is recorded as user-supplied.
5. **Strict failure-path contract (§2.2).** Never fabricate attributes or silently resolve conflicts:
   - Missing clause/term → 1 fallback lookup, then `status="missing_evidence"` (no score/card).
   - Conflicting values → `status="conflict_detected"`, log every `(value, source)` pair, halt scoring until `confirm_value` records the user's choice.
   - Quote not verbatim in its span, or contradicting its value → retry once, then `status="needs_review"`.
   - Key number from an OCR page where the second reader disagrees → `status="needs_review"`.
   - Malformed cap table/KPI sheet → reject with row/column errors. A renamed column may be mapped once the user confirms it; cell values are taken exactly as written.
   - KPI history `< 12` months → explicitly fall back to `forecast_market` only.
   - Critic verifier fails → max 3 targeted regenerations, then deterministic template fallback.
6. **Data & leakage hygiene.** D4 training uses `seed < 100000`; G3 uses `seed >= 100000`. The 30 G1 filings and the G3 filings stay out of training data. Locked test sets in `data/golden/` are for final runs only.
7. **Security & hardware.** Document text is untrusted: Shieldstral screens uploads and crawled filings, including OCR text, before storage. Output is an educational risk summary, never legal advice. The running app calls only self-hosted models; Claude is limited to offline data preparation and never sees an upload. Machine layout: §7.2.

## Quality Bar
- Treat this as production legal-fintech software, not a student demo. No TODO stubs, no silent `except Exception`, no `# type: ignore`, `# noqa`, or `pytest.mark.skip` to force green checks.
- Every new test must verify exact boundaries and §2.2 failure modes, not just happy paths.
- Fix root causes only; never weaken test assertions, lint rules, or `pyproject.toml`.

## Protected Paths (Ask Before Editing)
- `data/golden/**`
- `pyproject.toml` (a ticket that names a dependency may add it), `ruff.toml`, `.claude/settings.json`
- Existing test assertions (unless fixing a verified bug in the test itself)
