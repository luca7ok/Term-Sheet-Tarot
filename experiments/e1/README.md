# E1: chunking variants

E1 compares the chunking variants by Recall@10 and nDCG@10 on G2 dev (`docs/milestone2-architecture.md` §7). C0 to C2 exist. C3 and C4 are not built.

## Result

No variant finds more of the evidence. Recall@10 is 0.80 to 0.82 for all three, and no gap is bigger than noise. C2 ranks the evidence higher than C1 (nDCG@10 +0.039), which is the effect of its header. C2 and C0 cannot be told apart. C2 stays the default (`TAROT_VARIANT=c2`).

| Variant | Chunks per filing | Relevant chunks per question | Random Recall@10 | Recall@10 | nDCG@10 |
| --- | --- | --- | --- | --- | --- |
| C0 recursive 512 tokens | 50.6 | 2.48 | 0.385 | **0.816** | 0.627 |
| C1 per section | 71.8 | 2.66 | 0.296 | 0.795 | 0.602 |
| C2 per section + header | 71.8 | 2.66 | 0.296 | 0.807 | **0.641** |

Differences, with 95% intervals from a bootstrap that resamples filings (questions in one filing are not independent):

| Pair | Recall@10 | nDCG@10 |
| --- | --- | --- |
| C2 − C0 | −0.010 [−0.056, +0.034] | +0.014 [−0.019, +0.051] |
| C2 − C1 | +0.012 [−0.036, +0.065] | **+0.039 [+0.014, +0.068]** |
| C0 − C1 | +0.022 [−0.007, +0.054] | +0.025 [−0.012, +0.062] |

By question type (Recall@10 / nDCG@10):

| Variant | Factoid (98) | Benchmark (39) |
| --- | --- | --- |
| C0 | 0.840 / 0.671 | 0.756 / 0.517 |
| C1 | 0.830 / 0.654 | 0.705 / 0.472 |
| C2 | 0.827 / 0.684 | 0.756 / 0.533 |

Benchmark questions ("How does the X clause compare with the NVCA default?") name no attribute, so they are harder for every variant.

## How to read the numbers

- Every variant scores two to three times the random baseline. Random Recall@10 is the chance that 10 chunks drawn at random from the filing touch the span.
- C0 makes fewer, longer chunks, so its random baseline is higher. Its recall lead over C1 is partly that.
- A chunk is relevant when it overlaps a supporting span by at least one character.

## Limits

- G2 `g2-v0.1` has 15 question templates (10 factoid, 5 benchmark), and its answers come from Claude-made G1 labels. See `data/golden/g2_qa/README.md`.
- Dev is 137 questions over 19 filings. Recall gaps under about 0.05 cannot be resolved.
- Dense search only. Hybrid search and reranking are E2.

## Setup

| Field | Value |
| --- | --- |
| Questions | G2 `g2-v0.1` dev (`data/golden/g2_qa`), 137 questions, 19 filings |
| Corpus | The 30 G1 filings, from the parsed text in `g1.json` (`tarot.retrieval.index_g1`). Search is filtered to one filing, so the other corpus filings do not change the result. |
| Embedding | `Qwen/Qwen3-Embedding-0.6B` at `97b0c614`, with the server's query instruction |
| Search | `tarot.retrieval.search.search`, the function behind the MCP `search_document` tool, k = 10 |
| Hardware | RTX 3060. Indexing takes about 4.5 min, scoring about 30 s. |

## Reproduce

```
uv sync --extra embed
uv run python -m tarot.retrieval.index_g1 --qdrant-path data/interim/e1/qdrant
uv run python -m tarot.retrieval.evaluate --qdrant-path data/interim/e1/qdrant --out experiments/e1/results.json
uv run python experiments/e1/analyze.py
```

`results.json` is the output of the second command. `analyze.py` prints the random baseline, the per-type scores and the bootstrap intervals. Do not score an index that another process is writing. A local `--qdrant-path` folder admits only one process, which rules that out.
