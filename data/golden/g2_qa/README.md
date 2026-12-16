# G2: question answering set (generated part)

| Field | Value |
| --- | --- |
| `dataset_version` | `g2-v0.1` |
| Source | G1 `g1-v1.0` (`data/golden/g1_extraction/g1.json`) |
| `corpus_snapshot` | `snap-2026-11-24-3060edae` (c2). Spans are offsets into the parsed text, which is the same for every chunking variant. |
| Generator | `tarot.golden.g2` |
| Human gold | **No.** The answers come from G1, and every G1 label was made by Claude agents. |

## Files

- `generated.jsonl`: 199 rows in the G2 row schema (`docs/milestone2-architecture.md` §3.4). `chunk_id` is `null`. An eval matches chunks to spans by offset overlap.
- `test_documents.txt`: the 8 filings of the locked test split. Every other filing is dev.

Rebuild with:

```
uv run python -m tarot.golden.g2 data/golden/g1_extraction/g1.json \
  --dataset-version g2-v0.1 --corpus-snapshot snap-2026-11-24-3060edae
```

`tests/test_golden_data.py` fails if the file and the generator drift apart.

## Contents

Each G1 clause gives two factoid questions and one comparison with the NVCA default. A question whose answer differs between clauses of the same filing (for example two series with different multiples) is skipped, because G1 does not record which series a clause covers. 75 questions were skipped this way. Clauses that agree share one row that cites every span.

Two more rules keep answers within what G1 records:

- **Board seats.** G1 counts only the seats a filing fixes and records open seats as 0. So the question asks for the fixed seats, not the whole board.
- **Pay-to-play.** An `anti_dilution` region covers only the price formula (C2), and a pay-to-play conversion sits elsewhere. When a clause has pay-to-play, its pay-to-play and comparison questions are skipped, because the cited span would not hold the evidence. 2 rows were skipped this way.

| | Rows | Factoid | Benchmark |
| --- | --- | --- | --- |
| All | 199 | 142 | 57 (18 match, 39 differ) |

## Split

Test is the 8 filings labelled twice: the 5 pilot filings and M01, M02 and M17. Their labels went through adjudication, so they are the most reliable. The split is by filing, so no filing is in both.

| Clause type | Dev | Test |
| --- | --- | --- |
| liquidation_preference | 26 | 10 |
| anti_dilution | 33 | 14 |
| board_composition | 45 | 21 |
| drag_along | 15 | 6 |
| protective_provisions | 18 | 11 |
| **Rows** | **137** | **62** |
| **Filings** | **19** | **8** |

M06, M20 and M23 have no G1 regions, so they have no rows.

## Gaps against the plan

The plan (`docs/milestone2-architecture.md` §3.3) mixes five question types. This set has two.

| Type | Planned share | Here |
| --- | --- | --- |
| Factoid | 30% | 71% |
| Comparison with benchmark | 20% | 29% |
| Multi-hop | 20% | none |
| Precedent | 15% | none |
| Unanswerable | 15% | none |

The plan has people write the multi-hop, precedent and unanswerable questions, about 100 (`docs/plans/week6-7-catchup.md`). Until they exist, scores on this set measure single-clause lookup only.

## Known issues

Answers inherit the open G1 questions in `data/golden/g1_extraction/README.md`. For example, M10's drag-along can also be triggered by one named holder selling (the Fortress Entity). The G1 options have no value for that, so the answer names only the board.
