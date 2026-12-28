# W1-07: Run the liquidation preference slice end to end

**Status:** in progress on `feat/w1-07-vertical-slice`

**What to build:** `python -m tarot.slice --document-id <ID> --run-id <ID>` prints a risk table row, the card and a verified paragraph for an indexed filing, and leaves a full trace.

## Files

- Create `src/tarot/slice/run.py`: `run_slice`
- Create `src/tarot/slice/__main__.py`
- Create `tests/test_slice.py`

## Read

From `docs/arhitecture.md`, read only: §3 ("The chain at a glance" table) and §3.6.

## Rules

- Chain the existing functions; add no new logic to them. Each step appends one trace record.
- `--exit-value`, `--invested` and `--ownership` are optional. Without all three, skip the payout and say so. Do not assume deal numbers.
- Output per §2.2: `missing_evidence` shows "Not found / Needs review"; `conflict_detected` shows both quotes side by side and asks which governs; `needs_review` shows "Needs manual review". None of them shows a score or card.
- Start with the template composer. The LLM composer arrives in W2-12. The template text still goes through all six checks, using `check_policy` from W1-09.
- Do not run E0 here. That is Wave 3.

## Edge cases and failure states to test

- [ ] End to end with a fake model for each status: `ok`, `missing_evidence`, `conflict_detected`, `needs_review`. Check both the printed output and the trace.
- [ ] `conflict_detected`: the trace holds both `(value, span)` pairs, and no scoring step was recorded.
- [ ] An unknown `document_id` exits non-zero with a clear message.
- [ ] Re-running with the same inputs gives the same score, card and template text.

## Dependencies

**Blocked by:**

- [W0-03](W0-03-run-traces.md) Write and read run traces under `runs/<run_id>/`
- [W1-04](W1-04-locate-and-merge.md) Handle a missing clause and conflicting clauses
- [W1-06](W1-06-critic.md) Verify a paragraph and fall back after three failures
- [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files

**Blocks:**

- [W2-24](W2-24-first-web-page.md) Show an upload and its risk table on a web page
- [W3-04](W3-04-run-e0-ocr-critic.md) Run E0, the OCR check and the critic test

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
