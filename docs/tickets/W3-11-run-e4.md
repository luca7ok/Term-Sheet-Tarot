# W3-11: Run E4: the agent against a fixed pipeline

**Status:** ready-for-agent

**What to build:** The report shows whether letting a model choose the tools is better than always running the same steps.

## Files

- Create `src/tarot/agents/fixed.py`: the same MCP tools in one fixed order
- Create `configs/e4_*.yaml`
- Modify `eval/run.py`: register E4
- Create `experiments/e4/`
- Create `tests/test_e4.py`

## Read

From `docs/arhitecture.md`, read only: §8.1 (E4 row), §8.2 (`G4-test` row) and §8.3.

## Rules

- Baseline: the fixed pipeline. Proposed: the W2-13 orchestrator. Both use the same tools, models and inputs.
- Metrics: correct tool choice, correct failure-path routing, task success and latency.
- The fixed pipeline follows the §2.2 rules too. Do not weaken it to make the agent look better.
- Run each scenario three times, because the agent can choose differently. Report how often the three runs disagree.
- Use the locked cases once, for the final run, with `--split test`. Do not change a prompt, threshold or rule after seeing them.
- Run with the real models from W2-19, not a fake one. Record the model revisions.
- Write results in the §8.3 format, with `ci_95`, `n_cases` and `case_ids_hash`.
- If runway, cap tables or precedent search were cut, list the scenarios that need them as not run.

## Edge cases and failure states to test

- [ ] Any allowed order of tools counts as correct.
- [ ] A forbidden tool call fails the scenario, even if the result is right.
- [ ] Reaching the tool-call limit is a failure.
- [ ] A scripted perfect agent scores 1.0.

## What a person must do

One person reads the failed scenarios and confirms that the agent was wrong and not the expected result.

## Dependencies

**Blocked by:**

- [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it
- [W2-13](W2-13-orchestrator-agent.md) Add the orchestrator agent
- [W2-19](W2-19-serving.md) Serve the models on the inference machines
- [W3-10](W3-10-agent-scenarios.md) Write the 30 agent scenarios (G4)

**Blocks:** nothing in Waves 0 to 3

## Done when

- [ ] The work a person must do is finished, and is described in the PR
- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
