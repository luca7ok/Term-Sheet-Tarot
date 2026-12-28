# W3-13: Prepare the user study (E9)

**Status:** ready-for-agent

**What to build:** Everything for the study is ready before the reading page is: the quiz, the plan, the consent text and the participants.

## Files

- Create `experiments/e9/plan.md`, `experiments/e9/quiz.md`, `experiments/e9/consent.md` and `experiments/e9/analyze.py`
- Create `tests/test_e9_analysis.py`

## Read

From `docs/arhitecture.md`, read only: §1.1 (research question), §8.1 (E9 row) and the "User study too small" row of §10.

## Rules

- Compare the tarot reading with the plain risk table.
- 10 to 15 participants. Measure the quiz score right after, the quiz score one week later, and a clarity rating.
- Each person sees both forms, with different term sheets. Balance which form comes first and which term sheet goes with it.
- Quiz questions are answered from the term sheet, and both forms give the information needed. The one-week quiz asks about the same term sheets with the questions in another order.
- Term sheets only, as §1.2 says. No cap table or KPI sheet.
- Write the plan, the quiz and the analysis before the first session, and do not change them afterwards.
- Report effect sizes with 95% intervals. The sample is small, so do not claim more than it shows.
- Store a participant number only. Names and contact details stay outside the repo.

## Edge cases and failure states to test

- [ ] The analysis runs on made-up data and gives a known effect size.
- [ ] A person who misses the second session is kept for the first measure and reported.
- [ ] Every quiz question has one correct answer, with its quote.
- [ ] The order plan is balanced for 10, 12 and 15 people.

## What a person must do

**A person finds 10 to 15 participants** who are not venture-capital experts, books both sessions one week apart, and checks whether the course needs approval for the study. Two people try the quiz first. This can start now.

## Dependencies

**Blocked by:** none, can start now

**Blocks:**

- [W3-14](W3-14-run-user-study.md) Run the user study (E9)

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
