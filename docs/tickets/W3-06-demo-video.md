# W3-06: Record the demo video

**Status:** ready-for-human

**What to build:** A video for the final presentation shows what the system can do, recorded from real runs.

## Files

- Create `docs/demo/script.md`: the shots, the files used and the run ids

## Read

From `docs/arhitecture.md`, read only: §1.1 and §9.

## Rules

- Show these six moments: (1) a scanned term sheet goes in and the steps light up on a view of the architecture; (2) the cards turn over; (3) a claim opens its quote; (4) the exit slider changes the payout; (5) a document with conflicting terms is caught and a hidden injection is quarantined; (6) the E3 results and the critic's catch rate.
- Everything shown is a real run. Where waiting time is sped up, say so on screen.
- Placeholder cards are fine if W2-26 is not done.
- Use term sheets we wrote or public filings. No personal data on screen.
- Do not commit the video file.

## Checks

- [ ] The run ids in the script exist and replay to the same score and cards.
- [ ] Every number on the results screen matches a file in `experiments/`.
- [ ] The conflict and the injection are real detections, not mock-ups.

## What a person must do

A person records, edits and checks the video.

## Dependencies

**Blocked by:**

- [W2-27](W2-27-reading-page.md) Show the three cards and open the quote behind each claim
- [W2-28](W2-28-confirm-page.md) Ask the user for missing and doubtful values on one page
- [W2-29](W2-29-exit-slider.md) Change the exit value and watch the payout
- [W3-03](W3-03-run-e3.md) Run E3: regex, untuned model and LoRA A
- [W3-04](W3-04-run-e0-ocr-critic.md) Run E0, the OCR check and the critic test

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] Every check above passes
- [ ] No code, test or gold file was changed
