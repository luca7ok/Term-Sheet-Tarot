# W0-03: Write and read run traces under `runs/<run_id>/`

**Status:** ready-for-agent

**What to build:** Any step can record its input, output and status under an explicit `run_id`, and any later step or tool can read it back. There is no hidden session state.

## Files

- Create `src/tarot/schemas/trace.py`: `TraceRecord`
- Create `src/tarot/traces.py`: `append`, `read`
- Modify `src/tarot/schemas/__init__.py`
- Modify `.gitignore`: add `runs/`
- Create `tests/test_traces.py`

## Read

From `docs/arhitecture.md`, read only: §3.6 (first sentence) and the Conflicting Evidence row of the §2.2 table.

## Rules

- Storage is one append-only file, `runs/<run_id>/trace.jsonl`, with one `TraceRecord` per line.
- `TraceRecord` fields: `run_id`, `document_id`, `clause_id` (nullable), `step`, `status`, `input`, `output`, `created_at` (timezone required).
- `run_id` must match `^[a-z0-9][a-z0-9-]{0,63}$`. It becomes a folder name, so this is a security check.
- The root folder is a parameter with default `runs/`, so tests use `tmp_path`.
- `read` raises on an unknown `run_id` and names it. A corrupt line raises with its line number. Never skip it silently.

## Edge cases and failure states to test

- [ ] `conflict_detected`: a record with two `(value, span)` pairs round-trips with both pairs intact.
- [ ] `missing_evidence` and `needs_review` records round-trip.
- [ ] Bad run ids are rejected: `../x`, `a/b`, empty, 65 characters, uppercase. 64 characters is accepted.
- [ ] Two runs do not see each other's records.
- [ ] A naive datetime is rejected.

## Dependencies

**Blocked by:**

- [W0-02](W0-02-clause-contracts.md) Add the extracted-clause and failure-state contracts

**Blocks:**

- [W1-07](W1-07-slice-cli.md) Run the liquidation preference slice end to end
- [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
