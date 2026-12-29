# W2-19: Serve the models on the inference machines

**Status:** done

**What to build:** One command on the RTX 5090 machine starts the language model, the policy model and, when needed, the OCR model. Adapters are added by setting a path.

## Files

- Create `serving/docker-compose.yml`
- Create `serving/README.md`: start, check, add an adapter, memory use
- Modify `.env.example`: the URLs and model names from W1-03, W1-09 and W1-15
- Modify `src/tarot/mcp_server/server.py`: the setting for embeddings on CPU
- Create `tests/test_serving_config.py`

## Read

From `docs/arhitecture.md`, read only: §7.2.

## Rules

- Check the vLLM documentation for current flags. Pin the image and model revisions.
  - **Exception: the OCR models are not pinned by revision.** PaddleX 3.8 downloads them itself and has no setting for the revision.
  - The risk: a fresh `paddlex-cache` volume gets the version that is published that day. A changed model can read a key number differently, and nothing reports that the model changed.
  - Settle this when the servers first run on the 5090. One way is to download the models at a chosen revision and point `model_dir` in the pipeline at them.
- Set `--gpu-memory-utilization` for each server so the total stays within the 32 GB of the RTX 5090, with at least 3 GB free while OCR runs.
- Bind ports to `127.0.0.1`, like the existing `docker-compose.yml`.
- It must start with no adapters, because the slice needs the untuned model before LoRA A exists.
- PaddleOCR-VL is a separate service that starts on demand. W1-15 calls it.
- The RTX 3060 machine runs the API, MCP server, Qdrant, embeddings and reranker. Timestral and RapidOCR run on its CPU. None of these is part of this file.
- The app reaches the 5090 machine through an SSH tunnel. Describe the command in the README, without real host names or users.
- The embedder refuses to run on CPU today. Pass its existing `allow_cpu` option from the server through a setting.

## Edge cases and failure states to test

- [ ] The test reads the YAML: memory fractions sum to under 0.9, ports are bound to localhost, and no image uses `latest`.
- [ ] By hand on the GPU machine: record `nvidia-smi` memory use in the README. If no GPU was available, say that it was not checked.
- [ ] Service down: covered by the W1-03 and W1-09 tests.

## Dependencies

**Blocked by:**

- [W1-03](W1-03-extract-one-span.md) Extract a liquidation preference from one span with checked evidence
- [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files

**Blocks:**

- [W3-03](W3-03-run-e3.md) Run E3: regex, untuned model and LoRA A
- [W3-04](W3-04-run-e0-ocr-critic.md) Run E0, the OCR check and the critic test
- [W3-05](W3-05-run-e5-narration.md) Run the E5 narration comparison
- [W3-07](W3-07-unanswerable-test.md) Test that the system admits when the answer is not there
- [W3-09](W3-09-llm-judge.md) Grade G2 answers with a judge model that people have checked
- [W3-11](W3-11-run-e4.md) Run E4: the agent against a fixed pipeline
- [W3-12](W3-12-run-e7.md) Run E7: set the Shieldstral thresholds

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
