# W3-10: Write the 30 agent scenarios (G4)

**Status:** ready-for-agent

**What to build:** There are 30 fixed situations that show whether the agent picks the right tools and handles failures correctly.

## Files

- Create `data/golden/g4_agent/scenarios.jsonl`, `data/golden/g4_agent/README.md` and the small input files
- Create `src/tarot/schemas/scenario.py`
- Create `tests/test_g4_data.py`

## Read

From `docs/arhitecture.md`, read only: §4.2 (G4 row), §6.2 and the §2.2 table.

## Rules

- Each scenario holds the request, the input files, the tools that must be called, the tools that must not be, the expected final status and what counts as success.
- Give the required order only where order matters. Several correct orders are allowed.
- Cover each §2.2 failure state, a SAFE, an unsupported document, a quarantined upload, KPI history of 11 and 12 months, and requests that need no reading at all.
- Add a few extra scenarios marked `dev` for building E4. The 30 are locked.
- `data/golden/**` is protected. Ask the owner before adding files.

## Edge cases and failure states to test

- [ ] Exactly 30 locked scenarios, with unique ids.
- [ ] Every tool name exists in §6.2.
- [ ] Every §2.2 state appears at least twice.
- [ ] No scenario requires and forbids the same tool.

## What a person must do

**Team members write the 30 scenarios** and their expected results. A second person checks the expected results. An agent may build the schema and the input files. This can start now.

## Dependencies

**Blocked by:** none, can start now

**Blocks:**

- [W3-11](W3-11-run-e4.md) Run E4: the agent against a fixed pipeline

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
