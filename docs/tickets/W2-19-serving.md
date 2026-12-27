# W2-19: Serve the base model, adapters and Shieldstral on one GPU

**Status:** ready-for-agent

**What to build:** One command starts the language model and the policy model within the 24 GB budget. Adapters are added by setting a path.

## Files

- Create `serving/docker-compose.yml`
- Create `serving/README.md`: start, check, add an adapter, memory use
- Modify `.env.example`: the URLs and model names from W1-03 and W1-09
- Create `tests/test_serving_config.py`

## Read

From `docs/arhitecture.md`, read only: §7.2.

## Rules

- Check the vLLM documentation for current flags. Pin the image and model revisions.
- Set `--gpu-memory-utilization` for each server so the total stays within §7.2.
- Bind ports to `127.0.0.1`, like the existing `docker-compose.yml`.
- It must start with no adapters, because the slice needs the untuned model before LoRA A exists.
- Embeddings and Timestral are not part of this file.

## Edge cases and failure states to test

- [ ] The test reads the YAML: memory fractions sum to under 0.9, ports are bound to localhost, and no image uses `latest`.
- [ ] By hand on the GPU machine: record `nvidia-smi` memory use in the README. If no GPU was available, say that it was not checked.
- [ ] Service down: covered by the W1-03 and W1-09 tests.

## Dependencies

**Blocked by:**

- [W1-03](W1-03-extract-one-span.md) Extract a liquidation preference from one span with checked evidence
- [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files

**Blocks:** nothing in Waves 0 to 2

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
