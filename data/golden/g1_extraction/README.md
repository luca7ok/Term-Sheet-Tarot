# G1: clause extraction gold set

| Field | Value |
| --- | --- |
| `dataset_version` | `g1-v1.0` |
| `annotation_guide_version` | `g1-guide-v2` (`docs/annotation-guide.md`, conventions C1 to C9) |
| `corpus_snapshot` | Parser `stdlib-regex-3`, the parser of `snap-2026-11-24-5f5048f6` (c0), `snap-2026-11-24-7c3c2110` (c1) and `snap-2026-11-24-3060edae` (c2). All three contain the 30 filings. Offsets index the parsed document text, which does not depend on the chunking variant. |
| Source | 30 SEC EDGAR S-1 exhibits: `pilot.txt` (5) and `main.txt` (25) |
| Pilot kappa | 0.975 (5 filings, two independent annotators) |
| Second-annotator kappa | 0.958 (3 main filings) |
| Human gold | **No.** Every label was made by Claude agents. See "Who labelled what". |

## Files

- `g1.json`: the gold set. A full Label Studio JSON export, 30 tasks and 209 regions. Load it with `tarot.golden.labelstudio.from_export`.
- `label_config.xml`: the Label Studio config, with the per-region `comment` field (C6).
- `pilot.txt`, `main.txt`: document ids.
- `agreement/`: the exports behind the two kappas. `pilot_a.json` and `pilot_b.json` are the pilot annotators. `check3_main.json` and `check3_blind.json` are the second-annotator check. Rerun with `uv run python -m tarot.golden.kappa A B`.
- `prelabels/`: the LLM labels from PR #4 (`g1-llm-v0`) and their meta file. They were the pre-label source for the main review only. They are not gold.

| Type | Regions |
| --- | --- |
| protective_provisions | 82 |
| liquidation_preference | 65 |
| anti_dilution | 30 |
| board_composition | 24 |
| drag_along | 8 |

Three main filings are out of scope under C1 and have no regions: M06 (an LLC agreement), M20 (an employee stockholders agreement) and M23 (a restricted stock agreement).

## Corpus

On 2026-12-14 the 30 exhibits were downloaded again from EDGAR Archives into `data/raw/edgar`, which git ignores. For all 30, the text that `tarot.ingest.parse.parse_file` (`stdlib-regex-3`) produces is identical to the task text in `g1.json`. So the offsets are valid against the indexed corpus.

## Who labelled what

The team was short on time, so the steps in `docs/plans/g1-label-fixes.md` that call for a person were done by Claude agents (Claude Opus 5.5). The repo owner set the agents up and ran them. Each agent worked in its own context.

- **Conventions (step 0).** The C1 to C6 proposals from the plan went into the guide without a separate team sign-off. C7 to C9 were added while adjudicating the main review.
- **Main set (25 filings).** Nine reviewer agents, about 3 filings each, started from the snapped LLM pre-labels. They followed the step 3 routine and the step 4 fix list. They re-read each document and re-derived every attribute. The orchestrating agent then made two changes. It deleted the M21 board region, which had a placeholder seat count (C8). It deleted the M17 §3.3(b) director veto (C7).
- **Second-annotator check (step 6).** A separate agent labelled M01, M02 and M17 from scratch. It had the guide and the text only, and no access to any labels.
- **Pilot (step 7).** Two separate agents labelled the 5 pilot filings from scratch, each blind to the other and to every existing label. The orchestrating agent adjudicated the disagreements against the source text. The pilot annotators worked under `g1-guide-v2` as it stood before C7 to C9 were added.

**Caveat.** All annotators are the same model reading the same guide. The kappas measure whether the guide is applied consistently, not agreement between people. The pilot protocol's 0.7 gate is met only in that weaker sense. A human pass over the open questions below is still worthwhile.

## Agreement

**Pilot, 5 filings** (`agreement/pilot_a.json` against `agreement/pilot_b.json`). Overall kappa is 0.975.

| Type | Kappa |
| --- | --- |
| liquidation_preference | 0.980 |
| anti_dilution | 0.970 |
| board_composition | 1.000 |
| drag_along | 0.721 |
| protective_provisions | 0.998 |

There were 42 and 43 regions. Attribute exact match is 115/118 over 42 matched pairs.

Adjudication:
- **Calix, §6(b).** Deleted. The Series I and J share-increase consents match none of the seven veto matters. The PR #4 adjudication made the same call.
- **Calix, Series E-1.** Seniority set to `senior`, applying C4 as written: E-1 is paid before the §2(a)(vi) Series H tranche.
- **Calix, Series H tranche (§2(a)(vi)).** Multiple set to 0.21. The amount is $30M divided by the Series H shares outstanding, so this is an estimate using all authorised shares.
- **XStream, drag-along.** The region ends at the end of §4.1. §4.2 is a separate headed section on indemnification.

The adjudicated pilot has 41 regions.

**Second annotator, M01, M02 and M17** (`agreement/check3_main.json` against `agreement/check3_blind.json`). Overall kappa is 0.958.

| Type | Kappa |
| --- | --- |
| liquidation_preference | 0.936 |
| anti_dilution | 1.000 |
| board_composition | 0.806 |
| drag_along | 1.000 |
| protective_provisions | 1.000 |

Attribute exact match is 61/61. This was measured before the M17 §3.3(b) deletion, which both annotators had labelled.

**LLM pre-labels against reviewed main labels.** `prelabel_recall --pre-export` gives recall 0.95 and precision 0.92. Span kappa is 0.770, and anti_dilution is the lowest at 0.316 because of the C2 trims. Attribute exact match is 416/444.

## Open questions for a human pass

These are recorded in each region's comment and in the review notes:

- **Several series with different terms in one region.** The attributes follow one series and the comment names the others. This affects M05 (A and B: Series B is 2x and non-participating), M13 (only Series A participates), M18 and Calix.
- **Hybrid anti-dilution.** M25 is full ratchet for the first year, then narrow-based. M12 Series C is a weighted average above a floor and a ratchet below it. Each was given one `method`.
- **Drag triggers with no exact option.** A joint common-and-preferred vote is in M04 and XStream. A single sponsor's sale is in M10 and M21.
- **Seat-count edge cases.**
  - The CEO seat is counted as independent in M15 and M19.
  - Seats that only exist after a default are counted in M25 and are left out in M22.
- **Thresholds and consents without a percentage.**
  - "Both sponsors must approve" is counted as a supermajority in M15.
  - A consent of "three of the four largest holders" is counted as a supermajority in M08.
  - A consent held by one named holder is labelled with a nominal majority threshold (Interactive Strength §3.3.4).
