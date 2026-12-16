# Fixing the G1 labels from PR #4: step list

This is a working checklist for turning the LLM labels from PR #4 (now `data/golden/g1_extraction/prelabels/g1_llm_labels.json`) into G1 labels that follow `docs/annotation-guide.md` (`g1-guide-v1`). It covers the 25 main filings, which a person reviews starting from the LLM labels as pre-labels, then the 5 pilot filings, which follow the pilot protocol: two people label them from scratch.

The pre-labels already have their span edges snapped to sentence edges by `python -m tarot.golden.prelabel --from-export` (branch `feat/g1-llm-prelabels`), with section numbers and headings dropped. They still need a human check against every rule below.

**Status, 14 Dec 2026: done by Claude agents, not by people.** The team was short on time, so steps 0 to 8 were run by Claude agents, without Label Studio. The result is `data/golden/g1_extraction/g1.json` (30 filings, 209 regions). Pilot kappa is 0.975 and second-annotator kappa is 0.958. `data/golden/g1_extraction/README.md` records who labelled what, the adjudication decisions and the open questions for a human pass. The checkboxes below were not ticked one by one.

## Step 0. Agree the conventions first

The guide leaves these cases open, and the LLM labels handle them inconsistently. Agree them with the team before labelling, write them into the guide as `g1-guide-v2`, and apply them to every filing. The proposals below are what the filing list in step 4 assumes.

| # | Question | Proposal |
| --- | --- | --- |
| C1 | Which documents are in scope? The guide says "charters and voting agreements". | In scope: certificates of incorporation, and any voting, stockholders', shareholders' or securityholders' agreement among the company and its investors. Out of scope: agreements with one employee or holder (restricted stock agreement, employee stockholders agreement) and LLC agreements. Out-of-scope documents stay unlabelled. |
| C2 | How far does an `anti_dilution` region reach? Spans now range from 1k to 19k characters. | Only the price-based adjustment paragraph: from its first operative word ("In the event the Corporation shall issue … less than the Conversion Price") to the end of its formula and the definitions of the formula's letters. Leave out the "Additional Shares of Common" definition (rule 4), "no adjustment" waivers, deemed-issue and consideration sub-paragraphs, and split, dividend and recapitalisation adjustments (conversion mechanics, which are "none"). |
| C3 | Is a "remaining assets" paragraph its own `liquidation_preference` region? | No. It sets `participating` and `cap` on the series that share in the remainder, as the pilot adjudication in the PR did for Calix. Delete it as a region. |
| C4 | What `seniority` does a series get when it sits in the middle of a stack? | `senior` if it is paid before at least one other preferred series, `junior` if it is paid after all of them, `pari_passu` if it is paid together with all of them. |
| C5 | What `multiple` applies when the charter gives a per-share amount? | The per-share amount ÷ the series' original issue price. If no original issue price is stated, use the original conversion price. If neither is stated, use 1. |
| C6 | The guide asks for a comment on regions that cover several series, but `label_config.xml` has no comment field. | Add `<TextArea name="comment" toName="text" perRegion="true" editable="true" visibleWhen="region-selected"/>` to `label_config.xml`. `from_export` ignores fields it doesn't know. |

## Step 1. Get the filings and build the tasks

1. Get the raw filings. Try the crawl the index was built from first, since a match ties the labels to a committed corpus snapshot:
   - `data/raw/edgar`: the crawl behind the parser-v3 snapshots `snap-2026-11-24-*`.
   - `data/raw/edgar-v2`: Seles1's re-crawl of 2026-12-04, which the LLM labels were made from. Ask Seles1 for a copy.

   Both folders are git-ignored, so copy them from a teammate.
2. Build the pre-labelled tasks for the 25 main filings:

   ```sh
   uv run python -m tarot.golden.prelabel data/raw/edgar \
     data/golden/g1_extraction/main.txt \
     --from-export data/golden/g1_extraction/prelabels/g1_llm_labels.json \
     --out data/interim/main_tasks_llm.json
   ```

   The expected output is `25 tasks, 174 pre-labels`. If it stops with `parsed text differs from the export text`, try `data/raw/edgar-v2` instead. If that fails too, stop: the offsets don't fit the current parser, and the labels can't be imported.
3. Note which folder worked. It decides `corpus_snapshot` in step 7.

## Step 2. Set up Label Studio (guide, "Install and open Label Studio")

1. `mkdir -p .label_studio && sudo chown 1001 .label_studio && docker compose up -d label-studio`
2. Open http://localhost:8080, sign up locally, and create a project named `g1-main-<yourname>`.
3. Labeling Setup → Custom template → paste `data/golden/g1_extraction/label_config.xml`, including the C6 comment field if the team agreed it.
4. In the project settings, turn on showing predictions to annotators (pre-labelling) and pick model version `g1-llm-v0`.
5. Import `data/interim/main_tasks_llm.json`. Each task should open with the LLM regions and their attribute values filled in.

## Step 3. The review routine for every task

Work through the filing list in step 4. For each task:

1. **Read the whole document once** and note every clause of the five types it contains. The pre-labels miss very little, but check.
2. **For each pre-label** (one checkbox in step 4):
   1. Find it with the search phrase: Ctrl+F in the browser, or click it in the Regions panel. When several regions start the same way, the "mentions Series X" note tells them apart.
   2. Apply the specific fix if the list gives one.
   3. **Span** (guide, "Span rules"):
      - [ ] It starts at the clause's first operative word and ends at its last (rule 2), with sub-paragraphs and provisos inside.
      - [ ] There's no heading or section number at the start (rule 3).
      - [ ] It doesn't label a definition: a "Deemed Liquidation Event" or "Additional Shares of Common" definition is used for attributes only (rule 4).
      - [ ] It isn't a nested sub-clause labelled on its own: sub-items belong to the parent region (rule 5).
      - [ ] It doesn't overlap another region of the same type (rule 6). Avoid cross-type overlap.
      - [ ] Edges are on word boundaries (rule 7).
   4. **Type and scope** (guide, "What counts as none"): the region is not a definition, recital, heading, dividend, redemption or conversion mechanic, general voting right, or a cross-reference that doesn't state the term. If it only restates another clause, keep the original and delete the restatement.
   5. **Attributes**: set every field for the type (guide, "The five clause types"):
      - `liquidation_preference`:
        - [ ] `multiple` follows C5. Compare the preference with the original issue price.
        - [ ] `participating` is true only if the series shares in the remainder with common (C3).
        - [ ] `cap` is set only when participating, as a total-return multiple.
        - [ ] `seniority` follows C4.
        - [ ] One region per series (rule 1). A region covering several series gets a comment (C6).
      - `anti_dilution`:
        - [ ] `method` comes from the formula's denominator. Counting common plus options and convertibles is `broad_based`. Counting less is `narrow_based`. The price simply resetting to the new price is `full_ratchet`. `none` only if the charter says no adjustment applies.
        - [ ] `pay_to_play` is true if holders who skip a round lose protection or are converted.
      - `board_composition`:
        - [ ] Count only the seats the charter fixes, not the bylaws (worked example 2).
        - [ ] `investor_seats` are elected by preferred alone or by series.
        - [ ] `common_seats` are elected by common alone.
        - [ ] `independent_seats` are elected jointly with a fixed number, or required to be independent.
        - [ ] The three counts sum to at least 1.
      - `drag_along`:
        - [ ] `trigger_holders` lists every group whose approval triggers the drag.
        - [ ] `founder_carve_outs` is true if founders or common get different terms.
      - `protective_provisions`:
        - [ ] `veto_matters` lists only the matters the text names; don't infer from NVCA. Re-read every item in the list. The LLM often missed `liquidation_or_sale` (merger or consolidation), `redemption` and `dividends`.
        - [ ] `voting_threshold` is `supermajority` only above 50% of the series. Resolve defined terms such as "Preferred Majority" or "Requisite Majority" from the definitions section.
3. **Add any missed clause** as a new region.
4. **Submit** the task.

## Step 4. Filing list (25 main filings)

Each line is one pre-label with its search phrase and current attributes. Fixes found in the review are listed under the line. Lines without a fix still get the step 3 routine.

#### M01. `edgar-0001193125-17-286740-d403225dex31`

Certificate Of Incorporation Of Roku, Inc. 16 pre-labels.

- [ ] **board_composition**: find "For so long as any shares of Series A…" (mentions Series A) · investor_seats=5, common_seats=0, independent_seats=0
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" (mentions Series B) · veto_matters=amend_charter+redemption, voting_threshold=majority
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" (mentions Series C) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" (mentions Series D) · veto_matters=amend_charter, voting_threshold=majority
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" (mentions Series E) · veto_matters=liquidation_or_sale+new_senior_security+amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" (mentions Series F) · veto_matters=amend_charter+liquidation_or_sale+new_senior_security, voting_threshold=supermajority
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" (mentions Series G) · veto_matters=amend_charter+liquidation_or_sale+new_senior_security, voting_threshold=supermajority
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" (mentions Series H) · veto_matters=amend_charter+liquidation_or_sale+new_senior_security, voting_threshold=supermajority
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" · veto_matters=amend_charter, voting_threshold=majority
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" · veto_matters=amend_charter+redemption+dividends+liquidation_or_sale+new_senior_security, voting_threshold=majority
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" · veto_matters=change_board_size+amend_charter, voting_threshold=supermajority
- [ ] **liquidation_preference**: find "Upon any liquidation, dissolution, or winding up of the…" (mentions Series A, Series B, Series C, Series D) · multiple=1, participating=true, seniority=senior
- [ ] **liquidation_preference**: find "After payment of the full Series H Liquidation Preference…" (mentions Series A, Series B, Series C, Series D) · multiple=1, participating=true, seniority=senior
- [ ] **liquidation_preference**: find "After payment of the full Series H Liquidation Preference…" (mentions Series A, Series B, Series C, Series D) · multiple=1, participating=true, seniority=senior
- [ ] **liquidation_preference**: find "After the payment of the full Series H Liquidation…" (mentions Series A, Series F, Series G, Series H) · multiple=1, participating=true, seniority=junior
- [ ] **anti_dilution**: find "If at any time or from time to time…" · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** to the price-based adjustment paragraph only (convention C2): start at its first operative word, end after the formula and the definitions of its letters. Drop definitions, 'no adjustment' waivers, deemed-issue and consideration sub-paragraphs, and split or dividend adjustments.

#### M02. `edgar-0001193125-16-701310-d16274dex31`

Certificate Of Incorporation Of Everbridge, Inc. 4 pre-labels.

- [ ] **liquidation_preference**: find "The holders of Preferred Stock shall be entitled to…" (mentions Class A, Series A) · multiple=1, participating=false, seniority=pari_passu
- [ ] **board_composition**: find "Notwithstanding the provisions of Section C.3(a) above, (i) the…" · investor_seats=2, common_seats=2, independent_seats=0
- [ ] **anti_dilution**: find "In the event the Corporation shall issue Additional Shares…" · method=broad_based_weighted_average, pay_to_play=false
- [ ] **protective_provisions**: find "In addition to any other rights provided by law…" · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+redemption, voting_threshold=majority

#### M03. `edgar-0000950123-10-058363-w78367a1exv3w1`

Certificate Of Incorporation Of Nupathe Inc. 5 pre-labels.

- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series B) · multiple=1, participating=true, seniority=senior
- [ ] **liquidation_preference**: find "After payment of all preferential amounts required to be…" (mentions Series A, Series B) · multiple=1, participating=true, cap=4, seniority=junior
- [ ] **board_composition**: find "For so long as the Series B Preferred Stock…" (mentions Series B) · investor_seats=4, common_seats=0, independent_seats=0
- [ ] **anti_dilution**: find "Except as provided in ARTICLE IVC.6.3.1(f) and ARTICLE IVC.6.3.2,…" · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** to the price-based adjustment paragraph only (convention C2): start at its first operative word, end after the formula and the definitions of its letters. Drop definitions, 'no adjustment' waivers, deemed-issue and consideration sub-paragraphs, and split or dividend adjustments. The formula follows 'by the following fraction:' in the next paragraph; keep it.
- [ ] **protective_provisions**: find "For so long as not less than 5% of…" · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+debt_above_threshold+redemption, voting_threshold=supermajority

#### M04. `edgar-0001193125-11-230109-dex1035`

Amended And Restated Voting Agreement. 4 pre-labels.

- [ ] **board_composition**: find "Subject to the rights of the Stockholders of the…" · investor_seats=4, common_seats=2, independent_seats=1
- [ ] **drag_along**: find "In the event that the Board and the holders…" · trigger_holders=board+preferred_majority+common_majority, founder_carve_outs=true
- [ ] **board_composition**: find "Subject to the rights of the Stockholders of the…" · investor_seats=5, common_seats=2, independent_seats=1
- [ ] **drag_along**: find "“(e) upon the consummation of the Proposed Sale, (i)…" · trigger_holders=board+preferred_majority+common_majority, founder_carve_outs=false

#### M05. `edgar-0000950153-07-001192-p73585a2exv3w1`

Certificate Of Incorporation. 6 pre-labels.

- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series B) · multiple=1, participating=false, seniority=pari_passu
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series B) · multiple=1, participating=true, cap=1.5, seniority=pari_passu
  - **Team call** (convention C3). Remaining-assets clause with a $0.2167 Series A cap. Proposed: delete it, and give region (a) (covers A and B) `participating = true` with the cap. Add a note that only Series A participates.
- [ ] **anti_dilution**: find "If the Corporation shall issue, on or after the…" (mentions Series A, Series B) · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** to the price-based adjustment paragraph only (convention C2): start at its first operative word, end after the formula and the definitions of its letters. Drop definitions, 'no adjustment' waivers, deemed-issue and consideration sub-paragraphs, and split or dividend adjustments.
- [ ] **board_composition**: find "The Board of Directors shall consist of ten (10)…" · investor_seats=5, common_seats=3, independent_seats=2
- [ ] **protective_provisions**: find "Except as otherwise required by law or this Amended…" · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+redemption, voting_threshold=majority
- [ ] **protective_provisions**: find "So long as 750,000 shares of Series Preferred shall…" · veto_matters=debt_above_threshold, voting_threshold=majority

#### M06. `edgar-0001047469-16-015697-a2229814zex-10_3`

Cwgs Enterprises, Llc Amended And Restated Limited Liability Company Agreement. 1 pre-labels.

- [ ] **drag_along**: find "In the event that the Corporate Board and the…" · trigger_holders=board+common_majority, founder_carve_outs=false
  - **Scope (convention C1):** LLC agreement, out of scope under the proposed rule. Delete this region.

#### M07. `edgar-0001193125-18-221363-d96446dex33`

Certificate Of Incorporation Of Bloom Energy Corporation. 10 pre-labels.

- [ ] **protective_provisions**: find "Notwithstanding the foregoing, in the event of a reduction…" · veto_matters=liquidation_or_sale, voting_threshold=majority
- [ ] **liquidation_preference**: find "The holders of the Preferred shall be entitled to…" (mentions Class A, Class B) · multiple=1, participating=false, seniority=pari_passu
- [ ] **anti_dilution**: find "In the event the outstanding shares of Class A…" (mentions Class A, Class B) · method=none, pay_to_play=false
  - **Delete.** Stock-split adjustment: conversion mechanics, so 'none' under the guide. This charter has no price-based anti-dilution clause, so leave anti_dilution unlabelled.
- [ ] **protective_provisions**: find "In addition to any other rights provided by law,…" · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+redemption, voting_threshold=supermajority
- [ ] **protective_provisions**: find "In addition to any other rights provided by law,…" (mentions Series D) · veto_matters=amend_charter, voting_threshold=majority
- [ ] **protective_provisions**: find "In addition to any other rights provided by law,…" (mentions Series E) · veto_matters=amend_charter, voting_threshold=majority
- [ ] **protective_provisions**: find "In addition to any other rights provided by law,…" (mentions Series F) · veto_matters=amend_charter, voting_threshold=majority
- [ ] **protective_provisions**: find "In addition to any other rights provided by law,…" (mentions Series G) · veto_matters=amend_charter, voting_threshold=majority
- [ ] **protective_provisions**: find "In addition to any other rights provided by law,…" · veto_matters=amend_charter+redemption, voting_threshold=majority
- [ ] **board_composition**: find "For so long as at least 3,000,000 shares (subject…" (mentions Series A) · investor_seats=4, common_seats=0, independent_seats=2

#### M08. `edgar-0001628280-20-016866-exhibit31-sx1a1`

Certificate Of Incorporation Of Pubmatlc, Inc. 9 pre-labels.

- [ ] **liquidation_preference**: find "The holders of each share of Series D Preferred…" (mentions Series A, Series B, Series D) · multiple=1, participating=true, cap=2.5, seniority=senior
- [ ] **liquidation_preference**: find "After the payment or setting aside for payment to…" (mentions Series C, Series D) · multiple=1, participating=false, seniority=junior
- [ ] **liquidation_preference**: find "After the payment or setting aside for payment to…" (mentions Series B, Series C, Series D) · multiple=1, participating=false, seniority=junior
- [ ] **liquidation_preference**: find "After the payment or setting aside for payment to…" (mentions Series A, Series B, Series C, Series D) · multiple=1.585, participating=false, seniority=junior
  - Series A multiple **1.585** = $1.0146 Liquidation Preference ÷ $0.6401 Original Conversion Price. Keep it; B, C and D are 1.0 by the same method.
- [ ] **liquidation_preference**: find "After the payment or setting aside for payment to…" (mentions Series D) · multiple=1, participating=true, cap=2.5, seniority=senior
  - **Delete** (convention C3). This is the remaining-assets clause. Keep `participating = true, cap = 2.5` on the Series D region and `false` on the others.
- [ ] **anti_dilution**: find "No adjustment in the Conversion Price of a particular…" · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** (convention C2): start at 'In the event' under '(iv)Adjustment of Conversion Price Upon Issuance of Additional Shares of Common.', end at the last sentence of (iv).
- [ ] **board_composition**: find "The holders of Series D Preferred Stock, voting as…" (mentions Series A, Series B, Series C, Series D) · investor_seats=3, common_seats=2, independent_seats=0
- [ ] **protective_provisions**: find "As long as at least 5,000,000 shares (as adjusted…" · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+debt_above_threshold+redemption, voting_threshold=supermajority
- [ ] **protective_provisions**: find "As long as at least 1,500,000 shares (as adjusted…" (mentions Series D) · veto_matters=amend_charter+liquidation_or_sale+redemption, voting_threshold=majority

#### M09. `edgar-0001193125-18-214117-d447521dex31`

Certificate Of Incorporation Of Allakos Inc. 6 pre-labels.

- [ ] **liquidation_preference**: find "In the event of any Liquidation Event (as defined…" (mentions Series A, Series B) · multiple=1, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "In the event of any Liquidation Event, either voluntary…" (mentions Series A, Series B) · multiple=1, participating=false, seniority=junior
- [ ] **anti_dilution**: find "For purposes of this Section 4(d), “Additional Shares of…" · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** (convention C2): start at 'In the event' under '(iv) Adjustment of Conversion Price Upon Issuance of Additional Shares of Common.', end at the last sentence of (iv), before '(v) Determination of Consideration.'
- [ ] **board_composition**: find "So long as at least 1,000,000 shares (as adjusted…" (mentions Series B) · investor_seats=3, common_seats=2, independent_seats=0
- [ ] **protective_provisions**: find "So long as at least 1,000,000 shares of Preferred…" · veto_matters=new_senior_security+liquidation_or_sale+redemption+change_board_size+dividends+amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "In addition to any approval required by the protective…" (mentions Series B) · veto_matters=amend_charter, voting_threshold=supermajority

#### M10. `edgar-0000950123-05-012070-y10687a2exv4w4`

Stockholders And Voting Agreement. 1 pre-labels.

- [ ] **drag_along**: find "If (i) the board of directors of the Company…" · trigger_holders=board, founder_carve_outs=false

#### M11. `edgar-0001193125-07-255707-dex31`

Certificate Of Incorporation. 12 pre-labels.

- [ ] **protective_provisions**: find "As long as shares of Series A Preferred Stock,…" (mentions Series A, Series B, Series C, Series D) · veto_matters=dividends, voting_threshold=majority
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series B, Series C, Series D) · multiple=1, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series B, Series C, Series D) · multiple=1, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series B, Series C, Series D) · multiple=1, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series B, Series C, Series D) · multiple=1, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series B, Series C, Series D) · multiple=1, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series B, Series C) · multiple=1, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series B) · multiple=1, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series H) · multiple=1, participating=false, seniority=junior
- [ ] **anti_dilution**: find "If the Corporation shall issue any Additional Stock (as…" (mentions Series H) · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** to the price-based adjustment paragraph only (convention C2): start at its first operative word, end after the formula and the definitions of its letters. Drop definitions, 'no adjustment' waivers, deemed-issue and consideration sub-paragraphs, and split or dividend adjustments.
- [ ] **board_composition**: find "Notwithstanding the above, the holders of the Series H…" (mentions Series E, Series F, Series G, Series H) · investor_seats=6, common_seats=1, independent_seats=0
- [ ] **protective_provisions**: find "In addition to any other rights provided by law,…" (mentions Series A, Series B, Series C, Series D) · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+redemption, voting_threshold=majority

#### M12. `edgar-0000950130-02-001933-dex33`

Certificated Of Incorporation. 15 pre-labels.

- [ ] **liquidation_preference**: find "Upon the voluntary or involuntary liquidation, ------------------ winding-up or…" (mentions Series A) · multiple=1, participating=false, seniority=junior
- [ ] **protective_provisions**: find "At any time when shares --------------------------------------- of Series A…" (mentions Series A) · veto_matters=amend_charter, voting_threshold=majority
- [ ] **anti_dilution**: find "Subject in all events to the limitations set forth…" (mentions Series B) · method=full_ratchet, pay_to_play=false
  - **Trim** to the price-based adjustment paragraph only (convention C2): start at its first operative word, end after the formula and the definitions of its letters. Drop definitions, 'no adjustment' waivers, deemed-issue and consideration sub-paragraphs, and split or dividend adjustments. Re-check full_ratchet against the formula.
- [ ] **protective_provisions**: find "Notwithstanding any other paragraph or provision hereof, none of…" (mentions Series B) · veto_matters=amend_charter+dividends+redemption+new_senior_security+liquidation_or_sale, voting_threshold=supermajority
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series B) · multiple=1, participating=false, seniority=pari_passu
- [ ] **anti_dilution**: find "Subject in all events to the limitations set forth…" (mentions Series Z) · method=full_ratchet, pay_to_play=false
  - **Trim** to the price-based adjustment paragraph only (convention C2): start at its first operative word, end after the formula and the definitions of its letters. Drop definitions, 'no adjustment' waivers, deemed-issue and consideration sub-paragraphs, and split or dividend adjustments. Re-check full_ratchet against the formula.
- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series Z) · multiple=1, participating=false, seniority=junior
- [ ] **protective_provisions**: find "Unless the consent or approval of a greater number…" (mentions Series C) · veto_matters=new_senior_security+redemption+amend_charter+dividends+liquidation_or_sale, voting_threshold=supermajority
- [ ] **liquidation_preference**: find "If the Corporation shall commence a voluntary case under…" · multiple=1, participating=false, seniority=pari_passu
- [ ] **anti_dilution**: find "The Conversion Price shall be subject to adjustment as…" (mentions Series C) · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** to the price-based adjustment paragraph only (convention C2): start at its first operative word, end after the formula and the definitions of its letters. Drop definitions, 'no adjustment' waivers, deemed-issue and consideration sub-paragraphs, and split or dividend adjustments. Start at '(ii) (A) In case the Corporation/Company shall … issue shares'.
- [ ] **liquidation_preference**: find "Upon the voluntary or involuntary liquidation, winding-up or dissolution…" (mentions Series D) · multiple=1, participating=false, seniority=junior
- [ ] **anti_dilution**: find "The Conversion Price shall be subject to adjustment as…" · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** to the price-based adjustment paragraph only (convention C2): start at its first operative word, end after the formula and the definitions of its letters. Drop definitions, 'no adjustment' waivers, deemed-issue and consideration sub-paragraphs, and split or dividend adjustments. Start at '(ii) (A) In case the Corporation/Company shall … issue shares'.
- [ ] **protective_provisions**: find "Without affirmative vote or written consent of the holders…" (mentions Series D) · veto_matters=new_senior_security, voting_threshold=majority
- [ ] **liquidation_preference**: find "If the Corporation shall liquidate, dissolve or wind up…" (mentions Series E) · multiple=1, participating=false, seniority=pari_passu
- [ ] **liquidation_preference**: find "If the Corporation shall liquidate, dissolve or wind up…" (mentions Series F) · multiple=1, participating=false, seniority=pari_passu

#### M13. `edgar-0001193125-14-100746-d648720dex31`

Certificate Of Incorporation Of Aerohive Networks, Inc. 9 pre-labels.

- [ ] **liquidation_preference**: find "In the event of any Liquidation Event (as defined…" · multiple=1.0, participating=false, seniority=pari_passu
- [ ] **anti_dilution**: find "For purposes of this Section 4(d), “Additional Shares of…" · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** (convention C2): start at 'In the event' under '(iv) Adjustment of Conversion Price Upon Issuance of Additional Shares of Common.', end at the last sentence of (iv), before '(v) Determination of Consideration.'
- [ ] **board_composition**: find "So long as at least 1,000,000 shares (as adjusted…" (mentions Series A) · investor_seats=3, common_seats=2, independent_seats=1
- [ ] **protective_provisions**: find "So long as at least 1,000,000 shares (as adjusted…" · veto_matters=new_senior_security+change_board_size+dividends+redemption+liquidation_or_sale, voting_threshold=supermajority
- [ ] **protective_provisions**: find "So long as at least 1,000,000 shares (as adjusted…" (mentions Series A) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "So long as at least 1,000,000 shares (as adjusted…" (mentions Series B) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "So long as at least 1,000,000 shares (as adjusted…" (mentions Series C) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "So long as at least 1,000,000 shares (as adjusted…" (mentions Series D) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "So long as at least 1,000,000 shares (as adjusted…" (mentions Series E) · veto_matters=amend_charter, voting_threshold=supermajority

#### M14. `edgar-0001047469-12-009056-a2211119zex-3_1b`

Certificate Of Incorporation Of Kythera Biopharmaceuticals, Inc. 11 pre-labels.

- [ ] **liquidation_preference**: find "In the event of a Liquidation Event (as defined…" (mentions Series A, Series B, Series C, Series D) · multiple=1, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "Upon the completion of the payments in the full…" (mentions Series A, Series B, Series C) · multiple=1, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "Upon the completion of the payments of the full…" (mentions Series A, Series B) · multiple=1, participating=false, seniority=pari_passu
- [ ] **anti_dilution**: find "For purposes of this paragraph 4(d), “Additional Shares of…" · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** (convention C2): start at 'In the event' under '(iv) Adjustment of Conversion Price Upon Issuance of Additional Shares of Common.', end at the last sentence of (iv), before '(v) Determination of Consideration.'
- [ ] **board_composition**: find "So long as any shares of Series C Preferred…" (mentions Series C) · investor_seats=4, common_seats=1, independent_seats=1
- [ ] **protective_provisions**: find "As long as any of the Preferred Stock shall…" · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+redemption, voting_threshold=supermajority
- [ ] **protective_provisions**: find "So long as at least 756,344 shares of Series…" (mentions Series C, Series D) · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+redemption, voting_threshold=majority
- [ ] **protective_provisions**: find "Consent of the holders of at least sixty percent…" (mentions Series D) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "Consent of the holders of at least sixty percent…" (mentions Series C) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "Consent of the holders of at least a majority…" (mentions Series B) · veto_matters=amend_charter, voting_threshold=majority
- [ ] **protective_provisions**: find "Consent of the holders of at least a majority…" (mentions Series A) · veto_matters=amend_charter, voting_threshold=majority

#### M15. `edgar-0001193125-09-143712-dex43`

Form Of Second Amended And Restated Shareholder'S Agreement. 3 pre-labels.

- [ ] **board_composition**: find "Subject to Sections 2.1.3, 2.1.5 and 2.1.6 and the…" · investor_seats=7, common_seats=0, independent_seats=4
- [ ] **protective_provisions**: find "Except as expressly provided in this Section 2.5 and…" · veto_matters=change_board_size+liquidation_or_sale+debt_above_threshold, voting_threshold=majority
- [ ] **drag_along**: find "With respect to a Change in Control which receives…" · trigger_holders=preferred_majority, founder_carve_outs=false

#### M16. `edgar-0001193125-19-048912-d627917dex32`

Certificate Of Incorporation Of Shockwave Medical, Inc. 10 pre-labels.

- [ ] **liquidation_preference**: find "The holders of the Series D Preferred Stock and…" (mentions Series A, Series A-1, Series B, Series C) · multiple=1.0, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "After payment has been made or set aside of…" (mentions Series A, Series A-1, Series B) · multiple=1.0, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "After payment has been made or set aside of…" (mentions Series A, Series A-1) · multiple=1.0, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "After payment has been made or set aside of…" (mentions Series A) · multiple=1.0, participating=false, seniority=junior
- [ ] **anti_dilution**: find "No adjustment in the Conversion Price of a particular…" · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** (convention C2): start at 'In the event' under '(iv) Adjustment of Conversion Price Upon Issuance of Additional Shares of Common.', end at the last sentence of (iv), before '(v) Determination of Consideration.'
- [ ] **board_composition**: find "So long as an aggregate of at least 1,000,000…" (mentions Series B, Series C, Series D) · investor_seats=4, common_seats=2, independent_seats=0
- [ ] **protective_provisions**: find "So long as any shares of Preferred Stock remain…" · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+debt_above_threshold+redemption, voting_threshold=supermajority
- [ ] **protective_provisions**: find "So long as any shares of Series D Preferred…" (mentions Series C, Series D) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "So long as any shares of Series D Preferred…" (mentions Series D) · veto_matters=amend_charter+liquidation_or_sale, voting_threshold=supermajority
- [ ] **protective_provisions**: find "So long as any shares of Series C Preferred…" (mentions Series C) · veto_matters=amend_charter+liquidation_or_sale, voting_threshold=supermajority

#### M17. `edgar-0001193125-11-335869-d198486dex41`

Form Of Second Amended And Restated Stockholders' Agreement. 3 pre-labels.

- [ ] **drag_along**: find "If a Dragging Stockholder proposes to Transfer to any…" · trigger_holders=common_majority, founder_carve_outs=false
- [ ] **board_composition**: find "For so long as the holders of the Class…" (mentions Class A) · investor_seats=0, common_seats=4, independent_seats=0
- [ ] **protective_provisions**: find "The Company shall not (and shall not permit any…" (mentions Class B) · veto_matters=amend_charter+change_board_size+redemption+liquidation_or_sale+new_senior_security, voting_threshold=majority

#### M18. `edgar-0000950148-01-501588-v72115a1ex3-1`

Certificate Of Incorporation Of Bam! Entertainment, Inc. 5 pre-labels.

- [ ] **liquidation_preference**: find "In the event of any liquidation, dissolution or winding…" (mentions Series A, Series B, Series C) · multiple=1.0, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "Subject to Section 4(j), the holders of not less…" · multiple=1.0, participating=false, seniority=senior
  - **Delete, then extend the parent.** This is the deemed-liquidation election, a sub-paragraph of the liquidation clause (guide worked example 1). Extend the 'In the event of any liquidation, dissolution or winding up' region to end with '…as if such transaction were a Liquidation.'
- [ ] **board_composition**: find "For so long as PAR Capital Management, Inc. and…" (mentions Series B, Series C) · investor_seats=1, common_seats=0, independent_seats=0
- [ ] **protective_provisions**: find "For so long as at least 150,000 shares of…" · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+debt_above_threshold+redemption, voting_threshold=majority
- [ ] **anti_dilution**: find "In the event the Corporation shall at any time…" · method=broad_based_weighted_average, pay_to_play=false

#### M19. `edgar-0001104659-24-097538-tm2332800d16_ex4-2`

Fourth Amended And Restated Shareholders Agreement. 4 pre-labels.

- [ ] **drag_along**: find "In the event that (i) a majority of the…" · trigger_holders=board+preferred_majority, founder_carve_outs=false
- [ ] **board_composition**: find "The Company shall have, and the Parties hereto agree…" · investor_seats=5, common_seats=0, independent_seats=4
- [ ] **protective_provisions**: find "Notwithstanding anything else contained herein, no Group Company shall…" · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+debt_above_threshold+redemption, voting_threshold=supermajority
- [ ] **protective_provisions**: find "the increase, reduction or cancellation of any of the…" (mentions Series A) · veto_matters=redemption, voting_threshold=majority
  - **Nested item (a)** (rule 5). Extend the start back to the first word of its lead-in sentence (the paragraph ending '…and of no force or effect:'). Refill `veto_matters` from every item in that list, and check the threshold against the 'Series A Majority Holders' definition.

#### M20. `edgar-0001047469-08-008020-a2186587zex-4_4`

Employee Stockholders Agreement. 1 pre-labels.

- [ ] **drag_along**: find "If Holdings intends to effect a Qualifying Transaction, Holdings…" · trigger_holders=common_majority, founder_carve_outs=false
  - **Scope (convention C1):** Employee Stockholders Agreement, out of scope under the proposed rule. Delete this region.

#### M21. `edgar-0000950129-04-004799-a99130a1exv4w2`

Stockholders' Agreement. 2 pre-labels.

- [ ] **drag_along**: find "So long as Apollo owns the Apollo Minimum, if…" · trigger_holders=common_majority, founder_carve_outs=false
- [ ] **board_composition**: find "So long as Apollo owns the Apollo Minimum and…" · investor_seats=0, common_seats=1, independent_seats=0

#### M22. `edgar-0001047469-08-002538-a2183006zex-3_1`

Certificate Of Incorporation Of Cardionet (Delaware), Inc. 15 pre-labels.

- [ ] **liquidation_preference**: find "In the event of any voluntary or involuntary liquidation,…" · multiple=1.0, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "After setting apart and paying in full the Mandatorily…" (mentions Series A, Series D-1) · multiple=1.0, participating=true, cap=3.0, seniority=junior
- [ ] **liquidation_preference**: find "After setting apart and paying in full the Mandatorily…" (mentions Series D, Series D-1) · multiple=1.0, participating=true, cap=1.5, seniority=junior
- [ ] **liquidation_preference**: find "After setting apart and paying in full the Mandatorily…" (mentions Series C, Series D, Series D-1) · multiple=1.0, participating=true, cap=3.0, seniority=junior
- [ ] **liquidation_preference**: find "After setting apart and paying in full the Mandatorily…" (mentions Series B, Series C, Series D, Series D-1) · multiple=1.0, participating=true, cap=3.0, seniority=junior
- [ ] **liquidation_preference**: find "After setting apart or paying in full the Mandatorily…" (mentions Series A, Series B, Series C, Series D) · multiple=1.0, participating=true, cap=3.0, seniority=junior
- [ ] **board_composition**: find "The authorized number of directors of the Corporation shall…" (mentions Series A, Series B) · investor_seats=4, common_seats=0, independent_seats=4
- [ ] **anti_dilution**: find "If at any time or from time to time…" · method=broad_based_weighted_average, pay_to_play=false
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+debt_above_threshold+redemption, voting_threshold=supermajority
- [ ] **protective_provisions**: find "In addition to any other vote or consent required…" · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "For so long as an aggregate of at least…" (mentions Series B) · veto_matters=amend_charter+new_senior_security+change_board_size+dividends+liquidation_or_sale+redemption, voting_threshold=supermajority
- [ ] **protective_provisions**: find "For so long as any shares of Series B…" (mentions Series B) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "For so long as any shares of Series C…" (mentions Series C) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "For so long as any shares of Series D…" (mentions Series D) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "For so long as any shares of Series D-1…" (mentions Series D-1) · veto_matters=amend_charter, voting_threshold=supermajority

#### M23. `edgar-0001193125-26-202398-odtx-ex10_12`

Equity Incentive Plan Form Of Restricted Stock Agreement. 0 pre-labels.

- [ ] Restricted stock agreement. Leave it unlabelled under convention C1, but read it: it has a '6. Drag-Along Right' section. Submit the task empty.

#### M24. `edgar-0001193125-06-114379-dex31`

Certificate Of Incorporation. 15 pre-labels.

- [ ] **liquidation_preference**: find "The holders of Series C-2 Preferred Stock shall first…" (mentions Series A, Series B, Series C, Series C-1) · multiple=2, participating=false, seniority=senior
- [ ] **liquidation_preference**: find "If, upon the completion of the distributions contemplated by…" (mentions Series B, Series C, Series C-1) · multiple=1, participating=false, seniority=pari_passu
- [ ] **liquidation_preference**: find "If, upon the completion of the distributions contemplated by…" (mentions Series A) · multiple=1, participating=false, seniority=junior
- [ ] **board_composition**: find "The holders of Series C Preferred Stock shall be…" (mentions Series B, Series C) · investor_seats=5, common_seats=0, independent_seats=0
- [ ] **anti_dilution**: find "In the event the Corporation proposes to undertake a…" (mentions Series B) · method=none, pay_to_play=true
  - **Delete.** Pay-to-play special conversion, not an anti-dilution clause. Record it as `pay_to_play` on the Series B region below.
- [ ] **anti_dilution**: find "In the event the Corporation shall at any time…" (mentions Series B) · method=narrow_based_weighted_average, pay_to_play=false
  - Series B region: set **pay_to_play = true** (Nonparticipating Investors are converted under IV.C.4(d)(ii)). Check narrow vs broad.
- [ ] **anti_dilution**: find "In the event the Corporation shall at any time…" (mentions Series C) · method=narrow_based_weighted_average, pay_to_play=false
- [ ] **anti_dilution**: find "In the event the Corporation shall at any time…" (mentions Series C) · method=narrow_based_weighted_average, pay_to_play=false
- [ ] **anti_dilution**: find "In the event the Corporation shall at any time…" (mentions Series C-2) · method=narrow_based_weighted_average, pay_to_play=false
- [ ] **protective_provisions**: find "Except where the vote or written consent of the…" (mentions Series A, Series B) · veto_matters=new_senior_security, voting_threshold=majority
- [ ] **protective_provisions**: find "Except where the vote or written consent of the…" (mentions Series B) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "Except where the vote or written consent of the…" (mentions Series C-1) · veto_matters=amend_charter, voting_threshold=majority
- [ ] **protective_provisions**: find "Except where the vote or written consent of the…" · veto_matters=new_senior_security+amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "Except where the vote or written consent of the…" · veto_matters=new_senior_security+amend_charter, voting_threshold=supermajority
- [ ] **protective_provisions**: find "Except where the vote or written consent of the…" (mentions Series A, Series B) · veto_matters=amend_charter+dividends+liquidation_or_sale+redemption, voting_threshold=supermajority

#### M25. `edgar-0001193125-05-233534-dex31`

Certificate Of Incorporation Of Aphton Corporation. 7 pre-labels.

- [ ] **board_composition**: find "If, at the time of any annual meeting of…" (mentions Series A) · investor_seats=2, common_seats=0, independent_seats=0
- [ ] **liquidation_preference**: find "Subject to the rights of the holders of any…" (mentions Series A) · multiple=1, participating=true, seniority=junior
- [ ] **protective_provisions**: find "If any proposed amendment to the Certificate of Incorporation…" (mentions Series A) · veto_matters=amend_charter, voting_threshold=supermajority
- [ ] **liquidation_preference**: find "If the Corporation shall commence a voluntary case under…" · multiple=1, participating=false, seniority=senior
- [ ] **anti_dilution**: find "If and whenever on or prior to the third…" · method=broad_based_weighted_average, pay_to_play=false
  - **Trim** to the price-based adjustment paragraph only (convention C2): start at its first operative word, end after the formula and the definitions of its letters. Drop definitions, 'no adjustment' waivers, deemed-issue and consideration sub-paragraphs, and split or dividend adjustments.
- [ ] **protective_provisions**: find "So long as any shares of Series A-1 Preferred…" (mentions Series A-1) · veto_matters=amend_charter, voting_threshold=majority
- [ ] **protective_provisions**: find "For so long as shares of Series A-1 Preferred…" (mentions Series A-1) · veto_matters=new_senior_security+dividends+redemption, voting_threshold=majority

## Step 5. Export and check your labels

1. Data Manager → Export → **JSON** (the full format, not JSON-MIN). Save the file as `data/interim/g1_main_<yourname>.json`.
2. Check that every region is valid. This raises with the region id and the reason:

   ```sh
   uv run python -c "import json; from tarot.golden.labelstudio import from_export; \
   g = from_export(json.load(open('data/interim/g1_main_<yourname>.json'))); \
   print(len(g), 'filings,', sum(map(len, g.values())), 'regions')"
   ```

3. Check the delete fixes in step 4 were applied: there should be no `anti_dilution` regions left in Bloom (M07), and no regions in M06 or M20 if C1 was agreed.

## Step 6. Second-annotator check (plan U9, safeguard 2)

1. A second person labels 3 of the 25 from scratch, without pre-labels and in a separate Label Studio instance (guide, step 4). Suggested: M01 Roku (long charter), M02 Everbridge (short charter) and M17 (stockholders' agreement). Build their tasks with:

   ```sh
   printf '%s\n' edgar-0001193125-17-286740-d403225dex31 edgar-0001193125-16-701310-d16274dex31 \
     edgar-0001193125-11-335869-d198486dex41 > data/interim/check3.txt
   uv run python -m tarot.golden.labelstudio data/raw/edgar data/interim/check3.txt > data/interim/check3_tasks.json
   ```

2. Export the same 3 tasks from both projects (select them in the Data Manager, then export), and run `uv run python -m tarot.golden.kappa yours.json theirs.json`. Kappa must be at least 0.7. If it isn't, read the per-type scores together and fix the guide before going further.

## Step 7. Pilot (5 filings), per the guide's pilot protocol

The LLM pilot labels are not used here: the pilot measures whether two people agree using the guide alone.

1. Two annotators each build plain tasks with `uv run python -m tarot.golden.labelstudio data/raw/edgar data/golden/g1_extraction/pilot.txt > data/interim/pilot_tasks.json`, and label them in separate instances. No pre-labels, and no discussion until both have exported.
2. Run `uv run python -m tarot.golden.kappa a.json b.json`.
   - At least 0.7: adjudicate the disagreements against the source text.
   - Below 0.7: revise the guide, bump the version, and relabel a fresh set of 5 filings.
3. Record the kappa, the per-type scores and the adjudication decisions.

## Step 8. Assemble G1

1. Merge the adjudicated pilot export and your main export into one Label Studio export, `data/golden/g1_extraction/g1.json`. `from_export` must accept it.
2. Write `data/golden/g1_extraction/README.md`, which architecture §3.2 requires:
   - `dataset_version`, e.g. `g1-v1.0`
   - `annotation_guide_version`, `g1-guide-v2`
   - `corpus_snapshot`: from step 1.3. If `data/raw/edgar` matched, use the parser-v3 snapshot `snap-2026-11-24-*` for the chunking variant the experiments use. If only `edgar-v2` matched, say that no indexed snapshot matches.
   - the pilot kappa and the second-annotator kappa
   - who labelled what
3. Keep `g1_llm_labels.json` only as the pre-label source: move it to `data/golden/g1_extraction/prelabels/` with its meta file, so nothing reads it as gold.
