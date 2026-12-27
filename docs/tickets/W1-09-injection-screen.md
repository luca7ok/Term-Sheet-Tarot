# W1-09: Screen uploads with Shieldstral and quarantine flagged files

**Status:** ready-for-agent

**What to build:** An upload with a prompt injection is quarantined before it is stored or indexed, and the user is told why. The same function later checks output for legal advice.

## Files

- Create `src/tarot/policy.py`: `check_policy`, `PolicyResult`
- Modify `src/tarot/ingest/parse.py`: split parsing from storing so the screen can run between them
- Modify `src/tarot/mcp_server/server.py`: screen inside `ingest_document`; add `status` and `policy` to the result
- Create `tests/test_policy.py`
- Modify `tests/test_mcp_server.py`: add a fake policy to the test `Deps`

## Read

From `docs/arhitecture.md`, read only: §1.4 (diagram and "Design rules for ingestion"), and the Failed Check (Ingestion / Policy) row of the §2.2 table.

## Rules

- Shieldstral is `[Unverified]`. Read its model card first and confirm the prompt and output format. If they do not fit, stop and ask.
- Call it over HTTP at `TAROT_POLICY_URL`. Inject the function through `Deps`, like the embedder.
- Policies: `prompt_injection` (uploads), `legal_advice` and `alarmism` (outputs). The result holds the policy id, score and threshold.
- Thresholds are named constants. E7 tunes them later.
- Screen long documents in overlapping windows. One flagged window flags the file.
- **Fail closed:** if the policy service is down, refuse the upload.
- Move flagged files to `quarantine/` inside the upload folder, and log the policy id and score.

## Edge cases and failure states to test

- [ ] A flagged upload stores nothing in SQLite, indexes nothing in Qdrant, and returns the policy id and score.
- [ ] A clean upload behaves as before.
- [ ] Service down: the upload fails and nothing is stored.
- [ ] A score exactly at the threshold is flagged.
- [ ] An injection that crosses a window boundary is caught.
- [ ] Re-uploading a document that was stored before this ticket is still screened.

## Dependencies

**Blocked by:**

- [W0-02](W0-02-clause-contracts.md) Add the extracted-clause and failure-state contracts

**Blocks:**

- [W1-07](W1-07-slice-cli.md) Run the liquidation preference slice end to end
- [W2-12](W2-12-mcp-reading-tools.md) Compose and verify the full reading over MCP
- [W2-19](W2-19-serving.md) Serve the base model, adapters and Shieldstral on one GPU

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
