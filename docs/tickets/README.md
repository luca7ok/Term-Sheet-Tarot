# Tickets: Waves 0 to 2

Take any ticket whose blockers are all done. Each file names the only spec sections to read.

**Paths.** The Implementation Status table writes paths relative to the package: its shipped `ingest/crawler.py` is really `src/tarot/ingest/crawler.py`. So `src/slice/`, `mcp_server/`, `agents/`, `forecasting/` and `simulation/` are under `src/tarot/` here. `rules/`, `eval/`, `configs/`, `notebooks/` and `serving/` are at the repo root.

## Decisions

| # | Decision | Tickets |
| --- | --- | --- |
| Q1 | One score-to-card mapping, in `rules/card_mapping.yaml`, built in W1-05 and reused everywhere | W1-05, W2-05 |
| Q2 | Draft weights, version `0.1-draft`, for the other four clause types. E8 calibrates them | W2-01, W2-02 |
| Q3 | W0-01 may add dependencies to `pyproject.toml`; tool settings are never loosened. A ticket that adds an MCP tool may append its name in `test_tools_listed` | W0-01 and the MCP tickets |
| Q4 | The user transcribes `data/market/sources.csv`. Tests use a synthetic fixture | W2-07, W2-09 |
| Q5 | `worse_than_benchmark` is true only when a non-base rule with positive points fires. `deviations` still lists every difference from the benchmark | W0-04, W1-01, W2-01, W2-02 |

All questions are resolved. Where Q5 and the §3.3 code differ, Q5 wins.

## Wave 0: shared contracts

| Ticket | Status | Blocked by |
| --- | --- | --- |
| [W0-01](W0-01-toolchain.md) Add mypy to the gates and add the project dependencies | ready-for-agent | none |
| [W0-02](W0-02-clause-contracts.md) Add the extracted-clause and failure-state contracts | ready-for-agent | W0-01 |
| [W0-03](W0-03-run-traces.md) Write and read run traces under `runs/<run_id>/` | ready-for-agent | W0-02 |
| [W0-04](W0-04-reading-contracts.md) Add the score, payout, fact sheet and reading contracts | ready-for-agent | W0-02 |

## Wave 1: vertical slice and independent streams

| Ticket | Status | Blocked by |
| --- | --- | --- |
| [W1-01](W1-01-rule-engine.md) Score a liquidation preference with the restricted rule engine | ready-for-agent | W0-04 |
| [W1-02](W1-02-payout-single-series.md) Simulate the payout for one preferred series | ready-for-agent | W0-04 |
| [W1-03](W1-03-extract-one-span.md) Extract a liquidation preference from one span with checked evidence | ready-for-agent | W0-02 |
| [W1-04](W1-04-locate-and-merge.md) Handle a missing clause and conflicting clauses | ready-for-agent | W1-03 |
| [W1-05](W1-05-card-and-template.md) Build the fact sheet, card and template paragraph | ready-for-agent | W1-01, W1-02 |
| [W1-06](W1-06-critic.md) Verify a paragraph and fall back after three failures | ready-for-agent | W1-05 |
| [W1-07](W1-07-slice-cli.md) Run the liquidation preference slice end to end | ready-for-agent | W0-03, W1-04, W1-06, W1-09 |
| [W1-08](W1-08-document-id-guard.md) Stop uploads from overwriting other documents | ready-for-agent | W0-01 |
| [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files | ready-for-agent | W0-02 |
| [W1-10](W1-10-pdf-docx.md) Ingest digital PDF and DOCX files | ready-for-agent | W0-01 |
| [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it | ready-for-agent | W0-01 |

## Wave 2: remaining tools, agents and notebooks

| Ticket | Status | Blocked by |
| --- | --- | --- |
| [W2-01](W2-01-rules-anti-dilution-board.md) Extract and score anti-dilution and board composition | ready-for-agent | W1-01, W1-04 |
| [W2-02](W2-02-rules-drag-protective.md) Extract and score drag-along and protective provisions | ready-for-agent | W2-01 |
| [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces | ready-for-agent | W0-03, W1-01, W1-02, W1-08 |
| [W2-04](W2-04-mcp-extract-classify.md) Expose `classify_instrument` and `extract_clauses` | ready-for-agent | W2-02, W2-03 |
| [W2-05](W2-05-draw-spread.md) Draw the three-card spread | ready-for-agent | W1-05, W2-02, W2-03, W2-09 |
| [W2-06](W2-06-load-company-data.md) Load a cap table or KPI sheet with exact errors | ready-for-agent | W0-02, W1-08 |
| [W2-07](W2-07-forecast-market.md) Forecast a market series with Timestral | ready-for-agent | W0-01, W2-03 |
| [W2-08](W2-08-forecast-runway.md) Forecast company runway from KPIs | ready-for-agent | W2-06, W2-07 |
| [W2-09](W2-09-payout-cap-table.md) Simulate payouts with a cap table and exit uncertainty | ready-for-agent | W1-02, W2-03, W2-06, W2-07 |
| [W2-10](W2-10-hybrid-rerank.md) Add hybrid search and reranking | ready-for-agent | W1-11 |
| [W2-11](W2-11-search-precedents.md) Expose `search_precedents` | ready-for-agent | W2-03, W2-10 |
| [W2-12](W2-12-mcp-reading-tools.md) Compose and verify the full reading over MCP | ready-for-agent | W1-06, W1-09, W2-05 |
| [W2-13](W2-13-orchestrator-agent.md) Add the orchestrator agent | ready-for-agent | W2-04, W2-08, W2-11, W2-12 |
| [W2-14](W2-14-tutor-agent.md) Answer follow-up questions with the tutor agent | ready-for-agent | W2-13 |
| [W2-15](W2-15-d4-training-export.md) Export D4 extraction training data with a seed guard | ready-for-agent | W2-02 |
| [W2-16](W2-16-notebook-lora-a.md) Write the LoRA A training notebook | ready-for-agent | W2-15 |
| [W2-17](W2-17-composer-training-export.md) Export composer training data | ready-for-agent | W2-12, W2-15 |
| [W2-18](W2-18-notebook-lora-b.md) Write the LoRA B training notebook | ready-for-agent | W2-16, W2-17 |
| [W2-19](W2-19-serving.md) Serve the base model, adapters and Shieldstral on one GPU | ready-for-agent | W1-03, W1-09 |

## Working in parallel

- Most Wave 2 tool tickets edit `src/tarot/mcp_server/server.py` and `tests/test_mcp_server.py`. Merge those one at a time.
- Only W0-01 changes `pyproject.toml` and `uv.lock`.

## Not ticketed

- `extract_context_covariates`: §9 drops deck covariates if they were not ready by 20 December. They were not.
- OCR for scanned PDFs, pay-to-play as its own clause, and founder vesting.
- Wave 3: end-to-end wiring and runs E0 to E5.
