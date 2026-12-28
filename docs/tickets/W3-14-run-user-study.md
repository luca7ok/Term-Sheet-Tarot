# W3-14: Run the user study (E9)

**Status:** ready-for-human

**What to build:** The report answers the research question: does the reading help non-experts understand and remember the risks better than the table alone?

## Files

- Create `experiments/e9/results.csv` and `experiments/e9/report.md`

## Read

From `docs/arhitecture.md`, read only: §8.1 (E9 row).

## Rules

- Follow the plan from W3-13 without changes. Record anything that went differently.
- Use the same finished readings for everyone. Freeze their run ids before the first session.
- The second quiz is seven days after the first. If the presentation comes earlier, report the first results and say that the one-week results are not in yet.
- Do not help participants with the content.

## Checks

- [ ] `results.csv` has participant numbers and no personal details.
- [ ] The numbers in the report come from `analyze.py`.
- [ ] People who dropped out are counted.

## What a person must do

**A person runs 10 to 15 sessions**, and sends or runs the second quiz seven days later.

## Dependencies

**Blocked by:**

- [W2-27](W2-27-reading-page.md) Show the three cards and open the quote behind each claim
- [W3-13](W3-13-prepare-user-study.md) Prepare the user study (E9)

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] Every check above passes
- [ ] No code, test or gold file was changed
