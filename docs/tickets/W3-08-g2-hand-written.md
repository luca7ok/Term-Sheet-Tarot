# W3-08: Write the multi-hop and precedent questions for G2

**Status:** ready-for-human

**What to build:** G2 has the hand-written questions the plan asks for, so answers can be judged on more than single-clause lookups.

## Files

- Create `data/golden/g2_qa/hand_written.jsonl`; modify `data/golden/g2_qa/README.md`
- Modify `tests/test_golden_data.py`: add checks for the new file; keep the existing ones

## Read

From `docs/arhitecture.md`, read only: §4.1 and §4.2 (G2 row).

## Rules

- **Write the 40 multi-hop questions first**, then the 30 precedent ones. If E2 is cut, precedent search is cut too, and the precedent questions cannot be run.
- **70 questions:** 40 multi-hop and 30 precedent. W3-07 adds the 30 unanswerable ones, which makes 100 written by people.
- The 199 generated rows cover the factoid and benchmark types. Results for generated and hand-written questions are always reported separately.
- Use the existing row schema. Every row has an answer and the exact spans that support it.
- Split by filing with the same 8 test filings. Test rows are locked.
- Multi-hop questions need two clauses, and cite both. Precedent questions name the indexed filings they cover.
- Precedent questions can only be answered once W2-11 exists. Without it, W3-09 reports them as not run.
- An agent may check the format and spans. It may not write the questions or answers.
- `data/golden/**` is protected. Ask the owner before adding the file.

## Checks

- [ ] Every span matches the stored text.
- [ ] The counts are exactly 40 and 30.
- [ ] No filing is in both splits.
- [ ] Every multi-hop row cites at least two clauses.

## What a person must do

**Team members write 70 questions and answers** from the filings. A second person answers a sample without seeing the first answers. This can start now.

## Dependencies

**Blocked by:** none, can start now

**Blocks:**

- [W3-09](W3-09-llm-judge.md) Grade G2 answers with a judge model that people have checked
- [W3-16](W3-16-run-e8.md) Run E8: test the ontology and the risk scores

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every check above passes, and `pytest` passes
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
