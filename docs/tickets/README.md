# Tickets: Waves 0 to 3

Take any ticket whose blockers are all done. Each file names the only spec sections to read. `ready-for-human` means a person does the main work.

**Paths.** The package is `src/tarot/`: `slice/`, `mcp_server/`, `agents/`, `forecasting/`, `simulation/` and `ingest/` are under it. `rules/`, `eval/`, `configs/`, `notebooks/` and `serving/` are at the repo root.

## Decisions

| # | Decision | Tickets |
| --- | --- | --- |
| Q1 | One score-to-card mapping, in `rules/card_mapping.yaml`, built in W1-05 and reused everywhere | W1-05, W2-05 |
| Q2 | Draft weights, version `0.1-draft`, for the other four clause types. E8 calibrates them | W2-01, W2-02 |
| Q3 | A ticket may add a dependency to `pyproject.toml` if it names it; tool settings are never loosened. A ticket that adds an MCP tool may append its name in `test_tools_listed` | W0-01, W1-16, W2-07, W2-24 and the MCP tickets |
| Q4 | The user transcribes `data/market/sources.csv`. Tests use a synthetic fixture | W2-07, W2-05, W3-15 |
| Q5 | `worse_than_benchmark` is true only when a non-base rule with positive points fires. `deviations` still lists every difference from the benchmark | W0-04, W1-01, W2-01, W2-02 |

All questions are resolved. Where Q5 and the §3.3 code differ, Q5 wins.

Decisions from December 2026:

| # | Decision | Tickets |
| --- | --- | --- |
| D1 | OCR is a key part of the system. It works page by page, and a second engine reads the key numbers again | W1-15, W1-16 |
| D2 | Extract every value the document states. Ask the user only for what is missing or in doubt | W2-20, W2-21, W2-28 |
| D3 | Templates state the facts. The model writes only narration that holds no facts | W2-12, W2-17, W2-18 |
| D4 | The Future card shows how hard the funding market looks, not a payout probability. The user sets the exit value | W2-05, W2-09, W2-29 |
| D5 | Users can delete a document, and uploads are deleted after 30 days | W2-22 |
| D6 | Claude may help to prepare training data offline. The running app calls only our own models | W2-32 |

**Cut order if time runs out:** night-sky view (W2-31), sound and extra animation, runway (W2-08), cap tables (W2-06, W2-09), LoRA B (W2-17, W2-18, W3-05), E2 (W2-10).

**Never cut:** the extraction checks, OCR, conflict handling, the injection screen, the three cards, the link from claim to quote, E3, E4 (W3-11), E6 (W3-15), E7 (W3-12), E8 (W3-16), the user study E9 (W3-13, W3-14), the LLM judge (W3-09) and the unanswerable-question test (W3-07), with their data (W3-08, W3-10) and the follow-up questions they need (W2-14).

If E2 is cut, precedent search (W2-11) is cut with it, and the 30 precedent questions of G2 are reported as not run.

## Where to start

Do these first, because most other work waits for them: W1-08, W1-12, W1-13 and W1-09. W1-08 merges before W1-09, because both change `ingest_document`.

People can start now on:

- Transcribing `data/market/sources.csv`, with `down_round_share` first. The Future card and E6 (W3-15) need it. The format is in W2-07.
- W3-01, W3-08, W3-10 and W3-13.
- Writing the cases for W3-07 and W3-12.
- Rating the dev clauses for W3-16, and the 10 E0 clauses for W3-04.
- Choosing a prototype in W2-25, once they are ready.

## Wave 0: shared contracts

| Ticket | Status | Blocked by |
| --- | --- | --- |
| [W0-01](W0-01-toolchain.md) Add mypy to the gates and add the project dependencies | done | none |
| [W0-02](W0-02-clause-contracts.md) Add the extracted-clause and failure-state contracts | done | W0-01 |
| [W0-03](W0-03-run-traces.md) Write and read run traces under `runs/<run_id>/` | done | W0-02 |
| [W0-04](W0-04-reading-contracts.md) Add the score, payout, fact sheet and reading contracts | done | W0-02 |

## Wave 1: vertical slice and independent streams

| Ticket | Status | Blocked by |
| --- | --- | --- |
| [W1-01](W1-01-rule-engine.md) Score a liquidation preference with the restricted rule engine | done | W0-04 |
| [W1-02](W1-02-payout-single-series.md) Simulate the payout for one preferred series | done | W0-04 |
| [W1-03](W1-03-extract-one-span.md) Extract a liquidation preference from one span with checked evidence | done | W0-02 |
| [W1-04](W1-04-locate-and-merge.md) Handle a missing clause and conflicting clauses | done | W1-03 |
| [W1-05](W1-05-card-and-template.md) Build the fact sheet, card and template paragraph | done | W1-01, W1-02 |
| [W1-06](W1-06-critic.md) Verify a paragraph and fall back after three failures | done | W1-05 |
| [W1-07](W1-07-slice-cli.md) Run the liquidation preference slice end to end | in progress on `feat/w1-07-vertical-slice` | W0-03, W1-04, W1-06, W1-09 |
| [W1-08](W1-08-document-id-guard.md) Stop uploads from overwriting other documents | ready-for-agent | W0-01 |
| [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files | ready-for-agent | W0-02, W1-08 |
| [W1-10](W1-10-pdf-docx.md) Ingest digital PDF and DOCX files | ready-for-agent | W0-01, W1-09 |
| [W1-11](W1-11-eval-harness.md) Build the evaluation harness and rerun E1 through it | ready-for-agent | W0-01 |
| [W1-12](W1-12-quote-supports-value.md) Check that a quote supports its value | ready-for-agent | W1-03 |
| [W1-13](W1-13-conflict-rules.md) Fix the unnamed-series and seniority conflict rules | ready-for-agent | W1-04 |
| [W1-14](W1-14-unnumbered-headings.md) Find headings without numbers | ready-for-agent | none |
| [W1-15](W1-15-ocr-pages.md) Read scanned pages with OCR | ready-for-agent | W1-09, W1-10 |
| [W1-16](W1-16-ocr-second-reader.md) Re-read key OCR numbers with a second engine | ready-for-agent | W1-12, W1-13, W1-15 |

## Wave 2: remaining tools, agents and notebooks

| Ticket | Status | Blocked by |
| --- | --- | --- |
| [W2-01](W2-01-rules-anti-dilution-board.md) Extract and score anti-dilution and board composition | ready-for-agent | W1-01, W1-04, W1-12, W1-13 |
| [W2-02](W2-02-rules-drag-protective.md) Extract and score drag-along and protective provisions | ready-for-agent | W2-01 |
| [W2-03](W2-03-mcp-scoring-tools.md) Expose `score_clause` and `simulate_payout` with run traces | ready-for-agent | W0-03, W1-01, W1-02, W1-08 |
| [W2-04](W2-04-mcp-extract-classify.md) Expose `classify_instrument` and `extract_clauses` | ready-for-agent | W2-02, W2-03 |
| [W2-05](W2-05-draw-spread.md) Draw the three-card spread | ready-for-agent | W1-05, W2-02, W2-03, W2-07 |
| [W2-06](W2-06-load-company-data.md) Load a cap table or KPI sheet with exact errors | ready-for-agent | W0-02, W1-08 |
| [W2-07](W2-07-forecast-market.md) Forecast a market series with Timestral | ready-for-agent | W0-01, W2-03 |
| [W2-08](W2-08-forecast-runway.md) Forecast company runway from KPIs | ready-for-agent | W2-06, W2-07 |
| [W2-09](W2-09-payout-cap-table.md) Simulate payouts with a cap table | ready-for-agent | W1-02, W2-03, W2-06, W2-20 |
| [W2-10](W2-10-hybrid-rerank.md) Add hybrid search and reranking, and run E2 | ready-for-agent | W1-11 |
| [W2-11](W2-11-search-precedents.md) Expose `search_precedents` | ready-for-agent | W2-03, W2-10 |
| [W2-12](W2-12-mcp-reading-tools.md) Compose and verify the full reading over MCP | ready-for-agent | W1-06, W1-09, W2-05 |
| [W2-13](W2-13-orchestrator-agent.md) Add the orchestrator agent | ready-for-agent | W2-04, W2-12, W2-20, W2-21 |
| [W2-14](W2-14-tutor-agent.md) Answer follow-up questions with the tutor agent | ready-for-agent | W1-09, W2-04 |
| [W2-15](W2-15-d4-training-export.md) Export D4 extraction training data with a seed guard | ready-for-agent | W2-02 |
| [W2-16](W2-16-notebook-lora-a.md) Write the LoRA A training notebook | ready-for-agent | W2-32 |
| [W2-17](W2-17-composer-training-export.md) Export narration prompts for LoRA B | ready-for-agent | W2-12, W2-15 |
| [W2-18](W2-18-notebook-lora-b.md) Write the LoRA B training notebook | ready-for-agent | W2-16, W2-17 |
| [W2-19](W2-19-serving.md) Serve the models on the inference machines | ready-for-agent | W1-03, W1-09 |
| [W2-20](W2-20-confirm-value.md) Let the user confirm or correct a value | ready-for-agent | W1-12, W1-13, W2-03 |
| [W2-21](W2-21-deal-numbers.md) Extract deal numbers and list what is missing | ready-for-agent | W1-12, W2-03 |
| [W2-22](W2-22-delete-document.md) Delete a user's document and everything made from it | ready-for-agent | W1-15, W2-03 |
| [W2-23](W2-23-defined-terms.md) Look up defined terms during extraction | ready-for-agent | W1-12 |
| [W2-24](W2-24-first-web-page.md) Show an upload and its risk table on a web page | ready-for-agent | W1-07, W1-10 |
| [W2-25](W2-25-design-prototypes.md) Prototype the tarot parlour and write `DESIGN.md` | ready-for-agent | none |
| [W2-26](W2-26-card-art.md) Create the card art | ready-for-agent | W2-25 |
| [W2-27](W2-27-reading-page.md) Show the three cards and open the quote behind each claim | ready-for-agent | W2-13, W2-24, W2-25 |
| [W2-28](W2-28-confirm-page.md) Ask the user for missing and doubtful values on one page | ready-for-agent | W2-20, W2-21, W2-24 |
| [W2-29](W2-29-exit-slider.md) Change the exit value and watch the payout | ready-for-agent | W2-21, W2-24 |
| [W2-30](W2-30-follow-up-page.md) Ask follow-up questions on the page | ready-for-agent | W2-14, W2-24 |
| [W2-31](W2-31-night-sky.md) Try the night-sky view | ready-for-agent | W2-27 |
| [W2-32](W2-32-varied-training-data.md) Make the training data more varied | ready-for-agent | W2-15 |

## Wave 3: final runs, user study and video

| Ticket | Status | Blocked by |
| --- | --- | --- |
| [W3-01](W3-01-check-test-labels.md) Check the labels of the 8 test filings | ready-for-human | none |
| [W3-02](W3-02-reading-ocr-test-sets.md) Build the readings, planted-error and OCR test sets | ready-for-agent | W2-15 |
| [W3-03](W3-03-run-e3.md) Run E3: regex, untuned model and LoRA A | ready-for-agent | W1-11, W2-16, W2-19, W3-01 |
| [W3-04](W3-04-run-e0-ocr-critic.md) Run E0, the OCR check and the critic test | ready-for-agent | W1-07, W1-11, W1-16, W2-12, W2-19, W3-02 |
| [W3-05](W3-05-run-e5-narration.md) Run the E5 narration comparison | ready-for-agent | W1-11, W2-18, W2-19, W3-02 |
| [W3-06](W3-06-demo-video.md) Record the demo video | ready-for-human | W2-27, W2-28, W2-29, W3-03, W3-04 |
| [W3-07](W3-07-unanswerable-test.md) Test that the system admits when the answer is not there | ready-for-agent | W1-11, W2-14, W2-19 |
| [W3-08](W3-08-g2-hand-written.md) Write the multi-hop and precedent questions for G2 | ready-for-human | none |
| [W3-09](W3-09-llm-judge.md) Grade G2 answers with a judge model that people have checked | ready-for-agent | W1-11, W2-14, W2-19, W3-07, W3-08 |
| [W3-10](W3-10-agent-scenarios.md) Write the 30 agent scenarios (G4) | ready-for-agent | none |
| [W3-11](W3-11-run-e4.md) Run E4: the agent against a fixed pipeline | ready-for-agent | W1-11, W2-13, W2-19, W3-10 |
| [W3-12](W3-12-run-e7.md) Run E7: set the Shieldstral thresholds | ready-for-agent | W1-09, W1-11, W2-19 |
| [W3-13](W3-13-prepare-user-study.md) Prepare the user study (E9) | ready-for-agent | none |
| [W3-14](W3-14-run-user-study.md) Run the user study (E9) | ready-for-human | W2-27, W3-13 |
| [W3-15](W3-15-run-e6.md) Run E6: test the market forecast on past quarters | ready-for-agent | W1-11, W2-07 |
| [W3-16](W3-16-run-e8.md) Run E8: test the ontology and the risk scores | ready-for-agent | W1-11, W2-02, W3-02, W3-08 |

## Working in parallel

- Most Wave 2 tool tickets edit `src/tarot/mcp_server/server.py` and `tests/test_mcp_server.py`. Merge those one at a time.
- W1-16, W2-07 and W2-24 may change `pyproject.toml` and `uv.lock`. Merge those one at a time.
- W3-03, W3-04, W3-05, W3-07, W3-09, W3-11, W3-12, W3-15 and W3-16 all register a run in `eval/run.py`, and so does W2-10. Merge those one at a time.
- `data/golden/**` is protected. Ask the owner before adding or changing files there.

## Not ticketed

- `extract_context_covariates`: §9 drops deck covariates if they were not ready by 20 December. They were not.
- Pay-to-play as its own clause, and founder vesting. The release has five clause types.
- Dropped, and reported as not done: E11 with G7, D7 and D8, the pitch deck upload, the chunking variants C3 and C4, the other embedding models and R3 to R5, the CUAD check, the ~500 synthetic G2 questions, and the second router model in E4.
