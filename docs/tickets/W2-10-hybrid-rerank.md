# W2-10: Add hybrid search and reranking, and run E2

**Status:** ready-for-agent

**What to build:** Search can combine dense and sparse results and rerank them, chosen by config, and E2 compares R0, R1 and R2 on the harness.

## Files

- Modify `src/tarot/ingest/index.py`: add a sparse vector to each chunk
- Modify `src/tarot/retrieval/search.py`: add a `mode` of `dense`, `hybrid` or `hybrid_rerank`
- Create `configs/e2_r0.yaml`, `configs/e2_r1.yaml` and `configs/e2_r2.yaml`
- Modify `eval/run.py`: register E2
- Create `experiments/e2/`: results and a short report
- Create `tests/test_hybrid.py`

## Read

From `docs/arhitecture.md`, read only: §5, "Retrieval pipeline" and "RAG ablations" bullets.

## Rules

- Use Qdrant's own BM25 sparse vectors and RRF. Check the installed `qdrant-client` documentation for the current API.
- Pipeline: filter, then dense plus sparse, then RRF top 50, then rerank to k.
- The default stays `dense` until E2 shows a gain.
- Existing collections have no sparse vector. Fail with "re-index needed" instead of quietly using dense search.
- Inject the reranker like the embedder. `Qwen3-Reranker-0.6B` is `[Unverified]`; read its model card first.
- Run E2 on the G2 dev split and choose the default from it. Then run R0 and the chosen one once on the locked test split.
- E2 is on the cut list. If it is cut, dense search stays.

## Edge cases and failure states to test

- [ ] `dense` gives the same results as before on the existing tests.
- [ ] A query for an exact defined term ranks its chunk first in `hybrid` when dense search does not.
- [ ] Hybrid search never returns a chunk from another document.
- [ ] A collection without sparse vectors raises the re-index error.
- [ ] Fewer than 50 candidates, and k larger than the number of chunks, both work.
- [ ] No other §2.2 state applies: an empty result is returned as empty, and callers decide.

## Dependencies

**Blocked by:**

- [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it

**Blocks:**

- [W2-11](W2-11-search-precedents.md) Expose `search_precedents`

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
