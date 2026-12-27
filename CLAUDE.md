# Term Sheet Tarot — Project Instructions

## Commands
- Test: `pytest` (single file: `pytest tests/test_<name>.py`)
- Lint & format: `ruff check .` / `ruff format --check .`
- Typecheck: `mypy src/`
- Eval harness: `python -m eval.run --exp-id <ID> --dataset-version <VER> --corpus-snapshot <SNAP> --baseline <YAML> --proposed <YAML> --out experiments/<ID>/results.json`

## Architecture & Pointers
- Full spec: `docs/arhitecture.md` — **never read the whole file**; read only the section referenced by your ticket.
- UI design system: `DESIGN.md` (load only for UI work).
- Scoped rules live in `.claude/rules/` and load automatically by path.

## Hard Architectural Invariants (Never Violate)
1. **LLM reads, deterministic code judges.** LLMs only extract attributes, extract deck covariates, and narrate grounded prose. Deterministic Python computes `score_clause`, `query_graph`, `draw_spread`, `simulate_payout`, and `verify_reading`. Never let an LLM compute a score, payout, card, or forecast number.
2. **No raw `eval()`.** Rule-engine conditions (`rules/*.yaml`) must run through a restricted AST whitelist (`and`/`or`/`not`, comparisons, `is not None`), with explicit guards for nullable attributes.
3. **Single source of truth for contracts.** Shared Pydantic v2 models in `src/schemas/` govern PydanticAI agents, the stateless MCP server (`2026-07-28` spec), and SQLite/trace storage (`runs/<run_id>/`).
4. **Stateless tools.** Every MCP tool takes explicit handles (`document_id`, `run_id`). Zero hidden session state.
5. **Strict failure-path contract (§2.2).** Never fabricate attributes or silently resolve conflicts:
   - Missing clause/term → 1 fallback lookup, then `status="missing_evidence"` (no score/card).
   - Conflicting spans/values → `status="conflict_detected"`, log both `(value, span)` pairs, halt auto-scoring.
   - Evidence quote not a verbatim substring of the source span → retry once, then `status="needs_review"`.
   - Malformed cap table/KPI sheet → reject with explicit row/column errors; never coerce or guess.
   - KPI history `< 12` months → explicitly fall back to `forecast_market` only.
   - Critic verifier fails → max 3 targeted regenerations, then deterministic template fallback.
6. **Data & leakage hygiene.** D4 synthetic training uses `seed < 100000`; G3 evaluation uses `seed >= 100000`. Never tune on locked test sets in `data/golden/`.
7. **Security & hardware.** Uploaded text is untrusted data (screened by Shieldstral before indexing); educational risk summary only, never legal advice. Serving targets 1× 24 GB GPU with $0 external LLM APIs (Timestral on CPU; card art and eval judge offline).

## Quality Bar
- Treat this as production legal-fintech software, not a student demo. No TODO stubs, no silent `except Exception`, no `# type: ignore`, `# noqa`, or `pytest.mark.skip` to force green checks.
- Every new test must verify exact boundaries and §2.2 failure modes, not just happy paths.
- Fix root causes only; never weaken test assertions, lint rules, or `pyproject.toml`.

## Protected Paths (Ask Before Editing)
- `data/golden/**`
- `pyproject.toml`, `ruff.toml`, `.claude/hooks/**`
- Existing test assertions (unless fixing a verified bug in the test itself)