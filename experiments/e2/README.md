# E2: hybrid search and reranking

E2 compares three retrieval modes on G2 (`data/golden/g2_qa`) using the E1 default chunking variant (`c2`, per-section + contextual header) and `k = 10`:

| Arm | Config | Mode | Pipeline |
| --- | --- | --- | --- |
| R0 | `configs/e2_r0.yaml` | `dense` | `document_id` filter -> dense cosine (`Qwen/Qwen3-Embedding-0.6B`) -> top `k` |
| R1 | `configs/e2_r1.yaml` | `hybrid` | `document_id` filter -> dense + Qdrant BM25 sparse (`Modifier.IDF`) -> RRF (top 50) -> top `k` |
| R2 | `configs/e2_r2.yaml` | `hybrid_rerank` | `document_id` filter -> dense + Qdrant BM25 sparse (`Modifier.IDF`) -> RRF (top 50) -> `Qwen/Qwen3-Reranker-0.6B` -> top `k` |

## Results on G2 dev (`g2-v0.1`, 137 questions, 19 filings)

### R0 (dense) vs R1 (hybrid + RRF) — `results-r0-vs-r1-dev.json`

| Metric | R0 (`dense`) | R1 (`hybrid`) | Delta (`R1 − R0`) | 95% filing bootstrap CI |
| --- | --- | --- | --- | --- |
| `recall@10` | `0.8066` | `0.8011` | `-0.0055` | `[-0.0540, +0.0414]` |
| `ndcg@10` | `0.6422` | `0.6179` | `-0.0243` | `[-0.0510, +0.0015]` |

R1 does not beat R0 on G2 dev: both `recall@10` (`-0.0055`) and `ndcg@10` (`-0.0243`) are slightly lower than dense C2, with 95% intervals spanning zero.

### R0 (dense) vs R2 (hybrid + rerank) — pending dedicated GPU host

- `R0` vs `R2` (`Qwen/Qwen3-Reranker-0.6B` over RRF top-50 candidates) hit Apple M4 MPS out-of-memory (`kIOGPUCommandBufferCallbackErrorOutOfMemory`) on this laptop and remains pending on a dedicated GPU host.
- Because R1 did not improve over R0 and R2 has not completed on dev, `DEFAULT_MODE` in `src/tarot/retrieval/search.py` stays `dense`, and the locked test split (`--split test`) remains untouched.
- End-to-end indexing, Qdrant BM25 sparse vectors + `Modifier.IDF`, RRF top-50 pooling, reranking, legacy-collection `"re-index needed"` enforcement, and the `eval.run --exp-id E2` harness are verified in `tests/test_hybrid.py`.

## Implementation notes

- **Sparse BM25:** The `"bm25"` sparse vector uses Qdrant's native `SparseVectorParams(modifier=Modifier.IDF)` paired with deterministic Okapi BM25 term-frequency weights (`k1 = 1.2`, `b = 0.75`, `avg_len = 256.0`) over lowercase word tokens, without `fastembed` stemming or stopword removal. This works identically in both local Qdrant (`:memory:` / on-disk) and Qdrant server with no additional dependency.
- **Model card verification (`Qwen/Qwen3-Reranker-0.6B`):** Checked against the official HuggingFace `Qwen/Qwen3-Reranker-0.6B` model card and pinned to revision `6e9e69830b95c52b5fd889b7690dda3329508de3` (`RERANKER_MODEL` in `src/tarot/retrieval/search.py`):
  - Architecture: causal LM (`AutoModelForCausalLM`), not a sequence classifier.
  - Tokenization: `AutoTokenizer.from_pretrained("Qwen/Qwen3-Reranker-0.6B", padding_side="left", revision=...)`, `max_length = 8192`.
  - Precision: loaded in `float16` on MPS and `bfloat16` on CUDA (default FP32 on CPU), with `[no, yes]` logits cast to `.float()` before `log_softmax`.
  - Scoring: wrap `<Instruct>: ...\n<Query>: ...\n<Document>: ...` in the model's system/user/assistant `<think>\n\n</think>\n\n` template, extract final-token logits for `"no"` and `"yes"`, and take `log_softmax([no, yes], dim=1)[:, 1].exp()`.

## Reproduce on a GPU host

```bash
uv sync --extra embed

# 1. Build the C2 index with dense + BM25 sparse vectors
uv run python -m tarot.retrieval.index_g1 --qdrant-path data/interim/e2/qdrant --variants c2

# 2. Evaluate R0 vs R1 and R0 vs R2 on G2 dev (137 questions, 19 filings)
uv run python -m eval.run \
  --exp-id E2 \
  --dataset-version g2-v0.1 \
  --corpus-snapshot snap-2026-11-24-3060edae \
  --baseline configs/e2_r0.yaml \
  --proposed configs/e2_r1.yaml \
  --out experiments/e2/results-r0-vs-r1-dev.json

uv run python -m eval.run \
  --exp-id E2 \
  --dataset-version g2-v0.1 \
  --corpus-snapshot snap-2026-11-24-3060edae \
  --baseline configs/e2_r0.yaml \
  --proposed configs/e2_r2.yaml \
  --out experiments/e2/results-r0-vs-r2-dev.json

# 3. Pick the default from dev; if R1 or R2 wins, run R0 vs winner ONCE on the locked test split
uv run python -m eval.run \
  --exp-id E2 \
  --split test \
  --dataset-version g2-v0.1 \
  --corpus-snapshot snap-2026-11-24-3060edae \
  --baseline configs/e2_r0.yaml \
  --proposed configs/e2_<winner>.yaml \
  --out experiments/e2/results-test.json
```
