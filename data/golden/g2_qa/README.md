# G2: question answering set (generated part)

| Field | Value |
| --- | --- |
| `dataset_version` | `g2-v0.1` |
| Source | G1 `g1-v1.0` (`data/golden/g1_extraction/g1.json`) |
| `corpus_snapshot` | `snap-2026-11-24-3060edae` (c2). Spans are offsets into the parsed text, which is the same for every chunking variant. |
| Generator | `tarot.golden.g2` |
| Human gold | **No.** The answers come from G1, and every G1 label was made by Claude agents. |

## Files

- `generated.jsonl`: 201 rows in the G2 row schema (`docs/milestone2-architecture.md` §3.4). `chunk_id` is `null`. An eval matches chunks to spans by offset overlap.
- `test_documents.txt`: the 8 filings of the locked test split. Every other filing is dev.

Rebuild with:

```
uv run python -m tarot.golden.g2 data/golden/g1_extraction/g1.json \
  --dataset-version g2-v0.1 --corpus-snapshot snap-2026-11-24-3060edae
```

`tests/test_golden_data.py` fails if the file and the generator drift apart.

## Contents

Each G1 clause gives two factoid questions and one comparison with the NVCA default. A question whose answer differs between clauses of the same filing (for example two series with different multiples) is skipped, because G1 does not record which series a clause covers. 75 questions were skipped this way. Clauses that agree share one row that cites every span.

| | Rows | Factoid | Benchmark |
| --- | --- | --- | --- |
| All | 201 | 143 | 58 (18 match, 40 differ) |

## Split

Test is the 8 filings labelled twice: the 5 pilot filings and M01, M02 and M17. Their labels went through adjudication, so they are the most reliable. The split is by filing, so no filing is in both.

| Clause type | Dev | Test |
| --- | --- | --- |
| liquidation_preference | 26 | 10 |
| anti_dilution | 35 | 14 |
| board_composition | 45 | 21 |
| drag_along | 15 | 6 |
| protective_provisions | 18 | 11 |
| **Rows** | **139** | **62** |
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
