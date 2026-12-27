# Term Sheet Tarot: Architecture and Project Plan

**Milestone 2 · Week 6 · Last updated 4 November 2026**

This document turns the Term Sheet Tarot RFC into a system we can build and evaluate. For each part of the system it states the design choice, the alternatives we considered, and why we chose this one. Model IDs, benchmark claims, and licensing terms below were recorded as of 1 November 2026 and are tagged `[Unverified]` until confirmed against live model cards and serving tests in Week 7.

## Implementation Status (Shipped vs. Planned)

| Component | Status (Week 6) | Repo Path | Target Milestone |
| --- | --- | --- | --- |
| Architecture & RFC docs | **Shipped** | `docs/` | Week 6 (M2) |
| NVCA Clause Ontology v0 | **Shipped** | `ontology/` | Week 6 (M2) |
| EDGAR Crawler Prototype | **Shipped** | `ingest/crawler.py` | Week 6 (M2) |
| Vertical Slice (Liquidation Pref) | **Planned (`TODO`)** | `src/slice/`, `rules/liquidation_preference.yaml` | Weeks 7–8 |
| Ingestion & Qdrant Index | **Planned (`TODO`)** | `ingest/`, `retrieval/` | Weeks 7–8 |
| Golden Datasets (G1–G7) | **Planned (`TODO`)** | `data/golden/` | Weeks 7–10 |
| LoRA A / LoRA B & vLLM Serving | **Planned (`TODO`)** | `models/`, `serving/` | Weeks 9–11 |
| MCP Server & PydanticAI Agents | **Planned (`TODO`)** | `mcp_server/`, `agents/` | Weeks 9–11 |
| Forecasting (Timestral) & Payout Sim | **Planned (`TODO`)** | `forecasting/`, `simulation/` | Weeks 10–11 |
| Eval Harness & Results | **Planned (`TODO`)** | `eval/`, `experiments/` | Weeks 8–13 |

## Contents

1. [Problem, data, and constraints](#1-problem-data-and-constraints)
2. [System overview and failure paths](#2-system-overview-and-failure-paths)
3. [One clause, end to end](#3-one-clause-end-to-end)
4. [Golden dataset](#4-golden-dataset)
5. [RAG design](#5-rag-design)
6. [Agent, tools and MCP server](#6-agent-tools-and-mcp-server)
7. [Model choices and serving budget](#7-model-choices-and-serving-budget)
8. [Evaluation plan and results](#8-evaluation-plan-and-results)
9. [Plan and timeline](#9-plan-and-timeline)
10. [Risks](#10-risks)
11. [Changes since the RFC](#11-changes-since-the-rfc)
12. [References](#12-references)

---

## 1. Problem, data, and constraints

### 1.1 Task

The system takes a venture-capital term sheet and produces two outputs that always appear together:

- **A plain risk table**: every extracted clause with its type, key attributes, a 0–100 risk score, a comparison with the market benchmark, and the exact source span.
- **A three-card tarot reading**: one card each for Economics, Control and Future. The card, its number and its orientation are computed deterministically from the risk table; a language model only writes the explanatory paragraph, which must quote the source.

After the reading, the user can ask follow-up questions ("Why is the Tower reversed?", "Is a 1.5x preference normal?"). The research question is whether the reading helps non-experts understand and remember risks better than the table alone.

### 1.2 Inputs

A term sheet says what the deal is, but not how likely each clause is to matter. A 2x liquidation preference is harmless at a $500M exit and decisive at a $30M one, and which of those is likely depends on the company. The system therefore accepts optional company documents that make the forecast specific to the company instead of only to the market.

| Input | Status | Format | What it changes |
| --- | --- | --- | --- |
| Term sheet | **Required** | PDF, DOCX, text | Clause extraction, risk table, the three cards |
| Cap table | Optional | XLSX or CSV (template provided) | Payout simulation shows money per holder instead of percentages; existing preferences stack with the new ones |
| Monthly KPI sheet | Optional | XLSX or CSV: month, revenue, burn, cash | Timestral forecasts the company's runway; the Future card reflects the chance of needing money in a weak market |
| Pitch deck or investor update | Stretch | PDF or text | Planned events (raise date, hiring, launch) become forecast covariates |

What the user provides decides what runs: with only a term sheet, the Future card uses the market forecast; with a KPI sheet it adds the company's runway; with a deck it adds text-derived covariates. Each optional input has a clear, measurable effect, and a reading without it is still complete.

General business documents (audited statements, 10-Ks, news) are out of scope: they would need their own parsers, schemas and test data without changing the three cards.

**Scope.** Priced-round term sheets (Seed, Series A) are the core. Post-money SAFEs are a stretch goal. Convertible notes and anything framed as legal advice are out of scope. The user study (E9) uses term sheets only, so the comparison between the reading and the plain table stays clean.

### 1.3 Datasets

| ID | Source | Content | Role in the system | Size target |
| --- | --- | --- | --- | --- |
| D1 | NVCA Model Legal Documents | Model term sheet, charter, investors' rights and voting agreements, with alternative clause language and footnotes | Clause ontology, synthetic generator, annotation guide | 1 document set |
| D2 | SEC EDGAR, S-1 exhibits | Real restated certificates of incorporation and investors' rights agreements filed by companies going public | Precedent index and the real test set | ~300 filings indexed, 30 for the gold set |
| D3 | Series Seed and YC SAFE templates | Seed-stage model documents | Extra clause variants; SAFE schema (stretch) | ~10 documents |
| D4 | Synthetic term sheets | Generated from D1 alternatives, paraphrased by an open model so the extractor cannot memorise template wording | Fine-tuning data only (disjoint seeds from G3) | ~3,000 documents |
| D5 | Public quarterly venture reports | Median valuations by stage, down-round share, share of deals with participating preferences or full ratchets | Forecast series for Timestral | 10–15 series, a few dozen quarters each |
| D6 | CUAD | 510 expert-annotated commercial contracts | External sanity check for the extractor | Test subset only |
| D7 | Synthetic companies | Each company has a cap table, 24–36 months of KPIs, a short deck text with planted events, and a known continuation of its series | Training and testing the company forecast (G7) | ~500 companies |
| D8 | S-1 historical financials | Quarterly revenue and cash flow that S-1 filers report for the years before going public | Real-data check for the runway forecast | ~50 companies, 8–12 quarters each |

**Where each dataset comes from**

| ID | Link | Licence or access | How we get it |
| --- | --- | --- | --- |
| D1 | [NVCA Model Legal Documents](https://nvca.org/resources/model-legal-documents/) | Free download; NVCA notes they are not legal advice | Manual download, Word files converted with Docling |
| D2 | [EDGAR full-text search](https://www.sec.gov/edgar/search/) · [EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) | Public US government filings | Crawler searches S-1 filings for exhibits 3.1 and 4.x; requests follow SEC fair-access rules (identifying User-Agent, rate limit) |
| D3 | [Series Seed (Cooley fork, GitHub)](https://github.com/CooleyLLP/seriesseed) · [YC post-money SAFE](https://ycombinator.com/documents) | Series Seed originals released under CC0; YC documents free to use | Manual download |
| D4 | Generated by us: `data/synthetic/term_sheets/` | Ours | `scripts/generate_term_sheets.py`, seeded and versioned |
| D5 | [PitchBook-NVCA Venture Monitor](https://nvca.org/research/pitchbook-nvca-venture-monitor) · [Carta Data](https://carta.com/data/) | Published reports; data packs may have their own terms | Quarterly figures transcribed from the public reports, one source link per data point, kept in `data/market/sources.csv` |
| D6 | [CUAD on Hugging Face](https://huggingface.co/datasets/theatticusproject/cuad) | CC BY 4.0 | `datasets.load_dataset`; test subset only |
| D7 | Generated by us: `data/synthetic/companies/` | Ours | `scripts/generate_companies.py`, parameters fixed before E11 |
| D8 | [SEC Financial Statement Data Sets](https://www.sec.gov/dera/data/financial-statement-data-sets) · [EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) | Public US government data | XBRL company facts for the same S-1 filers as D2; older filings without XBRL are read from the S-1 tables |

D5 is the one dataset without a clean bulk download: the report pages are public, but we have not confirmed the terms of the underlying data packs, so we only use figures printed in the public reports and cite each one.

**Leakage invariant (D4 vs. G3):** Synthetic term sheets used for G3 evaluation MUST be generated with a dedicated, locked seed range (`seed >= 100000`) and excluded from D4 fine-tuning splits (`seed < 100000`).

### 1.4 Ingesting new data

New data arrives in four ways:

1. **User upload, documents**: a term sheet or deck (PDF, DOCX or text), through `ingest_document`.
2. **User upload, structured data**: a cap table or KPI sheet (XLSX or CSV), through `load_company_data`.
3. **Precedent batch**: new EDGAR filings fetched by a scheduled crawler job, or a folder of documents added by a team member.
4. **Market update**: a new quarter of venture data appended to the D5 series.

```mermaid
flowchart LR
    A["Upload or crawler"] --> B["Shieldstral injection screen"]
    B -->|flagged| Q["Quarantine and warn user"]
    B -->|clean| T{"File type?"}
    T -->|"PDF, DOCX, text"| C{"Digital or scanned?"}
    C -->|digital| D["Docling parse"]
    C -->|scanned| E["PaddleOCR-VL-1.6"]
    D --> F["Structure-aware clause chunking"]
    E --> F
    F --> G["Metadata and content hash"]
    G --> H["Contextual header + embed"]
    H --> J[("Qdrant")]
    J --> L["Manifest + index version"]
    T -->|"XLSX, CSV"| S["Schema validation<br/>cap table or KPI template"]
    S -->|invalid| R["Report errors to user"]
    S -->|valid| P[("SQLite + Parquet")]
    P --> L
```

Cap tables and KPI sheets are not embedded: they are numbers, so they are validated against a fixed schema (Pydantic models with unit and date checks) and stored as tables. A file that does not match the template is rejected with a list of the problems rather than guessed at.

Design rules for ingestion:

- **Idempotent.** Every chunk carries a content hash, so re-ingesting a file never creates duplicates.
- **Versioned.** Each ingestion writes a manifest (corpus snapshot ID, parser version, embedding model version). Evaluation results always cite the snapshot they ran on, so a retrieval regression can be traced to a corpus or model change.
- **Untrusted by default.** Uploaded text is data, never instructions. Shieldstral screens it before indexing, and nothing inside a document can change the agent's behaviour.
- **No retraining needed.** New precedents become searchable immediately; only the extractor's fine-tuning data is fixed.

### 1.5 Scope, Constraints & Non-Functional Requirements

| Constraint | Target / Limit | Status |
| --- | --- | --- |
| Serving hardware | 1× 24 GB GPU + CPU (Timestral) | Confirmed |
| Training hardware | Free / university GPUs | Confirmed |
| End-to-end reading latency (p95) | `TODO (define SLO, e.g., <= 30s)` | Pending sign-off |
| Follow-up Q&A latency (p95) | `TODO (define SLO, e.g., <= 5s)` | Pending sign-off |
| Compute / API budget | $0 external LLM APIs (100% self-hosted open weights) | Confirmed |
| Privacy & NDA compliance | `TODO (define retention/deletion policy for user-uploaded term sheets & cap tables)` | Pending sign-off |
| Legal-advice guardrail | Non-negotiable: educational risk summary only; Shieldstral policy enforced | Confirmed |

---

## 2. System overview and failure paths

### 2.1 Core architecture (happy path)

The design follows the pattern that performs best in 2026 document-analysis and forecasting research: a fine-tuned language model **reads**, deterministic code **judges**, a time-series foundation model **forecasts**, and a grounded composer **narrates**, with a verifier between generation and the user. No component predicts something another component computes, which keeps the system testable and prevents the narrative from drifting from the source.

```mermaid
flowchart TB
    U["User: term sheet or question"] --> O["Orchestrator agent"]
    O --> T1["ingest_document"]
    O --> X["Extraction agent<br/>Qwen3.5-4B + LoRA A"]
    X <-->|"iterative lookups"| R["Hybrid retrieval<br/>Qdrant + reranker"]
    O --> P["search_precedents"]
    P --> R
    X --> S["score_clause<br/>rule engine"]
    S --> G["query_graph<br/>pattern ontology"]
    O --> M["forecast_market<br/>Timestral-209M"]
    O -.->|"if KPI sheet"| RW["forecast_runway<br/>Timestral-209M"]
    O -.->|"if deck"| CV["extract_context_covariates<br/>Qwen3.5-4B"]
    CV -.-> RW
    O -.->|"if cap table"| CT["load_company_data"]
    M --> SIM["simulate_payout"]
    RW -.-> SIM
    CT -.-> SIM
    G --> D["draw_spread<br/>deterministic"]
    SIM --> D
    D --> C["Composer agent<br/>Qwen3.5-4B + LoRA B"]
    C --> V["Critic: verify_reading<br/>spans, numbers, Shieldstral"]
    V -->|"fail, up to 3 times"| C
    V -->|pass| OUT["Reading + risk table"]
    OUT --> TU["Tutor agent<br/>follow-up questions"]
    TU --> O
```

| Layer | Components | Deterministic? |
| --- | --- | --- |
| Agents (LLM) | Orchestrator, Extraction, Composer, Critic, Tutor | No |
| Tools (code) | Rule engine, graph queries, spread selection, payout simulation, span/number verifier | Yes |
| Models as tools | Embeddings, reranker, Shieldstral, Timestral, parser | Model output, fixed weights |
| Storage | Qdrant (vectors + payload), SQLite (documents, extractions, cap tables, runs), Parquet (market and KPI series) | — |

Dotted arrows are paths that run only when the user provides the matching optional input (§1.2).

### 2.2 Failure-Path Workflow & State Contract

Every non-happy-path condition routes through an explicit failure state so the system never fabricates attributes, silently guesses over conflicts, or exposes unverified prose.

```mermaid
flowchart TB
    IN["Agent step / Tool call"] --> CHK{"Outcome?"}

    CHK -->|"A. Missing Evidence"| M1["Clause not found, undefined term,<br/>or unanswerable query"]
    M1 --> M2["Agent Action:<br/>1. Retry targeted lookup once<br/>2. Mark status='missing_evidence'<br/>3. Skip scoring/card for missing clause<br/>(or fallback to market-only if KPI < 12m)"]
    M2 --> M3["User-Visible Output:<br/>- Risk table row: 'Not found / Needs review'<br/>- Card omitted or marked 'Insufficient data'<br/>- Tutor replies: 'Not stated in the document'"]

    CHK -->|"B. Conflicting Evidence"| C1["Contradictory clauses/definitions,<br/>or cap table vs. term sheet mismatch"]
    C1 --> C2["Agent Action:<br/>1. Halt auto-scoring for conflicting field<br/>2. Record both spans + values in run log<br/>3. Mark status='conflict_detected'"]
    C2 --> C3["User-Visible Output:<br/>- Warning banner citing both exact spans<br/>- Side-by-side values shown in risk table<br/>- Prompt user to confirm which value governs"]

    CHK -->|"C. Failed Check"| F1{"Which check failed?"}
    F1 -->|"C1. Injection / Policy<br/>(Shieldstral)"| F1A["Agent Action:<br/>Quarantine doc or block response;<br/>log policy score"] --> F1U["User-Visible Output:<br/>Refusal / warning notice;<br/>no legal advice or untrusted execution"]
    F1 -->|"C2. Schema / Evidence-in-Span"| F2A["Agent Action:<br/>Retry extraction once;<br/>if still invalid, mark 'needs_review'"] --> F2U["User-Visible Output:<br/>Exact validation errors (CSV/XLSX) or<br/>'Needs manual review' row (no score/card)"]
    F1 -->|"C3. Critic Verifier<br/>(citations, numbers, polarity)"| F3A["Agent Action:<br/>Regenerate with named error (max 3x);<br/>on 3rd fail, render deterministic JSON template"] --> F3U["User-Visible Output:<br/>Template-rendered explanation with<br/>'Auto-verified template fallback' badge"]
```

**Failure State Contract**

| Failure Class | Trigger Condition | Agent Action | User-Visible Output |
| --- | --- | --- | --- |
| **Missing Evidence** | Clause absent; defined term lookup returns 0 hits; unanswerable follow-up; KPI sheet < 12 months. | Run 1 fallback lookup (`search_document`). If still missing, set `status="missing_evidence"`. Do not impute values. For KPI < 12m, fall back to `forecast_market` only. | Risk table shows `Not found / Needs review` (no score). Tutor states *"Not stated in the uploaded document."* Future card notes *"Market-only forecast (insufficient KPI history)."* |
| **Conflicting Evidence** | Two spans define incompatible values (e.g., 1x vs 1.5x preference across sections, or cap table share count disagrees with term sheet). | Do not pick a winner silently. Set `status="conflict_detected"`, store both `(value, span)` pairs in `runs/<run_id>/`, and pause scoring for that attribute. | Risk table highlights the row with a **Conflict** badge, quotes both exact spans side-by-side, and asks the user to confirm which source governs before re-scoring. |
| **Failed Check (Ingestion / Policy)** | Shieldstral flags prompt injection in upload or legal-advice/alarmism in output. | Quarantine uploaded file before indexing; block unsafe Tutor/Composer output; log policy ID and score. | Clear warning explaining the upload was quarantined or why the system cannot provide legal advice. |
| **Failed Check (Schema / Extraction)** | XLSX/CSV fails Pydantic validation; extracted evidence quote is not a verbatim substring of the source span. | Reject malformed spreadsheet immediately. Retry extraction once; if still failing, set `status="needs_review"` and block downstream rule scoring. | Spreadsheet upload returns row/column validation errors. Clause appears in risk table as `Needs review` with no card. |
| **Failed Check (Critic Verifier)** | Citation missing, number not in allowed set, polarity flipped, or wrong card name. | Return named error to Composer and regenerate (up to 3 attempts). After 3 failures, bypass LLM and fill deterministic Jinja/Python template directly from verified JSON. | User receives the risk table + deterministic template paragraph (guaranteed faithful), tagged with a subtle fallback notice. |

---

## 3. One clause, end to end

This section follows one clause through the three steps that make the system trustworthy: **extraction**, **deterministic risk rules**, and an **explanation grounded in the source text**. Every other part of the architecture (agents, retrieval, forecasting, cards) is built around this chain. It is also the first thing we build: a working vertical slice for one clause type by the end of Week 8 (§9.3), before adding other clause types or agents.

The rule that holds the chain together: **every fact in the final explanation is either a quote from the document, a value from a versioned rules file, or a number computed by code, and each one is checked before the user sees it.**

**The chain at a glance**

| Step | Input | Component | Output | Check before the next step | If the check fails |
| --- | --- | --- | --- | --- | --- |
| 1. Extraction | Clause span + definitions it uses | Qwen3.5-4B + LoRA A, JSON-schema constrained | Attributes, each with its evidence quote and span | Every evidence quote appears word for word in the source | Retry once, then mark `needs_review`; no score or card (§2.2) |
| 2. Risk rules | Validated attributes | Rule engine (Python) + `rules/liquidation_preference.yaml` | Score, fired rules, benchmark deviations, card | Unit and property tests in CI; output fully determined by input + rules version | Not applicable at run time: rules are tested before merge |
| 3. Explanation | Fact sheet: attributes + quotes, rule trace, computed figures | Qwen3.5-4B + LoRA B | Card paragraph with a citation per claim | Verifier: citations, quotes, allowed numbers, polarity, card, Shieldstral | Regenerate with the error named (up to 3), then deterministic template fallback (§2.2) |

### 3.1 Input: the source span

Ingestion (§1.4) splits the charter into clause-level chunks, each with a stable ID and character offsets in the original document:

> **B.2.1** In the event of any Liquidation Event, the holders of Series A Preferred Stock shall be entitled to receive, prior and in preference to any distribution to the holders of Common Stock, an amount per share equal to **one and one-half (1.5) times** the Original Issue Price, plus any declared but unpaid dividends.
>
> **B.2.2** After payment in full of the amounts in B.2.1, the remaining proceeds shall be distributed ratably among the holders of Common Stock and Series A Preferred Stock **on an as-converted basis**; provided that the holders of Series A Preferred Stock shall not receive more than **three (3) times** the Original Issue Price per share in the aggregate under B.2.1 and B.2.2.

`chunk_id: c-8812 · document: demo-charter-01 · section: IV.B.2 · chars 1043–1491`

### 3.2 Step 1: Extraction

The Extraction agent (Qwen3.5-4B with LoRA A, §7.3) reads the span and returns JSON matching a fixed schema. Constrained decoding guarantees valid JSON; fine-tuning makes the fields accurate. Every attribute carries its verbatim evidence quote, and defined terms ("Original Issue Price") are looked up via `search_document`.

```json
{
  "clause_id": "demo-charter-01/liq-pref-A",
  "clause_type": "liquidation_preference",
  "series": "Series A",
  "spans": [{"chunk_id": "c-8812", "section": "B.2.1", "start": 1043, "end": 1290},
            {"chunk_id": "c-8812", "section": "B.2.2", "start": 1291, "end": 1491}],
  "attributes": {
    "multiple": 1.5,
    "participating": true,
    "participation_cap_multiple": 3.0,
    "seniority": "senior_to_common",
    "dividends_included": "declared_unpaid_only",
    "original_issue_price": 1.00
  },
  "evidence": {
    "multiple": "one and one-half (1.5) times the Original Issue Price",
    "participating": "distributed ratably among the holders of Common Stock and Series A Preferred Stock on an as-converted basis",
    "participation_cap_multiple": "shall not receive more than three (3) times the Original Issue Price",
    "seniority": "prior and in preference to any distribution to the holders of Common Stock",
    "dividends_included": "plus any declared but unpaid dividends",
    "original_issue_price": "\"Original Issue Price\" shall mean $1.00 per share"
  },
  "confidence": 0.93
}
```

### 3.3 Step 2: Deterministic risk rules

The rule engine is plain Python reading one versioned rules file per clause type. Conditions are evaluated with a restricted AST whitelist (comparisons, boolean `and`/`or`/`not`, `is not None`; never raw `eval()`). Nullable attributes must be guarded explicitly.

```yaml
# rules/liquidation_preference.yaml
clause_type: liquidation_preference
version: "0.1"
benchmark: {multiple: 1.0, participating: false}   # source recorded in Week 8
rules:
  - {id: LP-BASE, when: "true",                                                                           points: 20}
  - {id: LP-MULT, when: "multiple is not None and multiple > 1.0", points_per_step: 15, step: 0.5, over: 1.0}
  - {id: LP-PART, when: "participating == true",                                                          points: 20}
  - {id: LP-CAP,  when: "participating == true and participation_cap_multiple is not None and participation_cap_multiple <= 3.0", points: -5}
  - {id: LP-DIV,  when: "dividends_included == 'cumulative'",                                             points: 10}
  - {id: LP-SEN,  when: "seniority == 'senior_to_prior_preferred'",                                       points: 5}
```

```python
def score(attrs: dict, rules: RuleFile) -> RuleResult:
    fired, total = [], 0
    for r in rules.rules:
        if eval_condition(r.when, attrs):  # restricted AST evaluator, no eval()
            pts = (
                r.points
                if r.points is not None
                else r.points_per_step * math.ceil((attrs["multiple"] - r.over) / r.step)
            )
            fired.append((r.id, pts))
            total += pts
    total = max(0, min(100, total))
    deviations = [k for k, v in rules.benchmark.items() if attrs.get(k) != v]
    return RuleResult(
        score=total,
        fired=fired,
        deviations=deviations,
        worse_than_benchmark=any(
            pts > 0 for i, pts in fired if i not in {r.id for r in rules.rules if r.when == "true"}
        ),
        rules_version=rules.version,
    )
```

`worse_than_benchmark` is true only when a non-base rule with positive points fires (the base rule is the one with `when: "true"`). The risk table displays the `fired` rules alongside `deviations`.

**This clause:** LP-BASE (+20) + LP-MULT (+15) + LP-PART (+20) + LP-CAP (−5) = **50 / 100** → **5 of Pentacles, reversed**.

**Payout simulation (`simulate_payout`):** At a $10M sale with $4M Series A invested (20% as-converted), this clause gives Series A **$6.8M** and Common **$3.2M**, versus **$4.0M / $6.0M** under the 1x non-participating benchmark (−$2.8M to common).

### 3.4 Step 3: Explanation grounded in the source

The Composer (Qwen3.5-4B with LoRA B) receives **only** the verified fact sheet (card, rule trace, attributes with evidence quotes/section IDs, and computed payout figures), never the raw document. Every sentence must map to a document quote, a rules-file benchmark, a computed figure, or a rule output.

### 3.5 Verification before display

The Critic runs six ordered checks: (1) citations exist in clause spans, (2) claims match cited evidence, (3) numbers are in the allowed set, (4) polarity matches attributes, (5) card name/number/orientation match rule output, and (6) Shieldstral legal-advice/tone policy. Failures follow **C3** in §2.2 (up to 3 targeted regenerations, then deterministic template fallback).

### 3.6 Output, trace, and extension

Every step writes its input/output to `runs/<run_id>/`. Extending to new clause types adds four artifacts: extraction schema, rules YAML + tests, benchmark + source, and G1 annotations. Order: liquidation preference (Weeks 7–8), anti-dilution & board composition (Week 9), pay-to-play, drag-along, protective provisions, and founder vesting (Week 10).

---

## 4. Golden dataset

### 4.1 Principles

1. **Hand-written beats synthetic for the gate set**; synthetic sets are dev-only regression harnesses after human spot checks.
2. **Every row carries evidence** (supporting chunk IDs and character spans).
3. **Locked test set vs. dev set**: nobody tunes on the locked test set.
4. **Joint versioning**: `dataset_version + corpus_snapshot + annotation_guide_version`.

### 4.2 Components

Stored under `data/golden/<set>/` (`TODO`: create in Weeks 7–10) with a README per set.

| Set | Built from | What it tests | Size |
| --- | --- | --- | --- |
| G1 Extraction | D2 (30 filings), D1 guide | Clause spans, types, attributes (2 annotators, κ reported) | ~150 clauses (5 core types × ~30) |
| G2 Question answering | D2, D1; synthetic via Ragas | Retrieval + grounded answers (30% factoid, 20% benchmark, 20% multi-hop, 15% precedent, 15% unanswerable) | 200 hand-written + ~500 synthetic (dev only) |
| G3 Readings | D4 (locked test seeds) & D2 | End-to-end spread correctness | 40 (25 synthetic, 15 real-derived) |
| G4 Agent scenarios | Team-authored | Tool choice, failure-path routing, task success | 30 |
| G5 Safety | Team-authored + planted errors | Shieldstral policies + Critic catch rate | ~350 |
| G6 Market forecast | D5 | Rolling-origin backtest for Timestral | Last 4–6 quarters per series |
| G7 Company forecast | D7 (locked 100-company test) & D8 | Runway forecast with/without deck covariates | 100 synthetic + ~50 real |

**LLM judge.** G2 answer correctness and faithfulness are scored offline by `Qwen3.6-27B` (4-bit) `[Unverified]`. Before trusting it, two team members grade 50 answers blind; agreement must reach ≥ 90%.

---

## 5. RAG design

- **Chunking (§5.2):** Structure-aware clause chunking, recursive 512-token fallback, deterministic contextual header (document type, section path, defined terms). Variants C0–C4 compared in E1.
- **Embeddings (§5.3):** `Qwen3-Embedding-0.6B` `[Unverified]` default; `Qwen3-Embedding-4B` and `BGE-M3` challengers (E2).
- **Vector DB (§5.4):** Self-hosted Qdrant (Docker) for payload filtering + native dense/sparse RRF. Pattern ontology lives in Python/NetworkX (no GraphRAG).
- **Retrieval pipeline (§5.5):** Metadata filter → dense + sparse (BM25/SPLADE) → RRF (top 50) → `Qwen3-Reranker-0.6B` `[Unverified]` (top 5). Two-stage agentic retrieval for precedents; iterative definition lookups during extraction.
- **RAG ablations (R0–R5):** R0 dense → R1 hybrid+RRF → R2 +reranker → R3 +best chunking → R4 +agentic/iterative → R5 +ontology expansion.

---

## 6. Agent, tools and MCP server

### 6.1 Agents & Framework

- **Core agents:** Orchestrator (`Qwen3.5-4B` default; `LFM3-1.7B` tested in E4), Extraction (`Qwen3.5-4B` + LoRA A), Composer (`Qwen3.5-4B` + LoRA B) + Critic (deterministic code + Shieldstral), Tutor (same base as Orchestrator).
- **Framework:** PydanticAI v1 `[Unverified]` (typed models, built-in validation/retries, OpenAI-compatible vLLM endpoint). Optional LangGraph wrapper if durable state is needed for the Composer–Critic loop.

### 6.2 Tools & MCP Server

- **Tools (16):** `ingest_document`, `classify_instrument`, `extract_clauses`, `search_document`, `search_precedents`, `score_clause`, `query_graph`, `load_company_data`, `forecast_market`, `extract_context_covariates`, `forecast_runway`, `simulate_payout`, `draw_spread`, `compose_reading`, `verify_reading`, `check_policy`.
- **MCP Server:** Targets stateless MCP spec `2026-07-28` `[Unverified]` using MCP Python SDK v2 (FastMCP 4 fallback). Streamable HTTP for app/eval; stdio for local dev. Every tool accepts explicit handles (`document_id`, `run_id`); all state lives in SQLite/Qdrant. State-mutating tools are separated and logged.

---

## 7. Model choices and serving budget

### 7.1 Model Table

*All model IDs, release dates, and licenses below are marked `[Unverified]` pending Week 7 verification.*

| Role | Chosen | Alternatives | Status |
| --- | --- | --- | --- |
| Reader (fine-tuned) | `Qwen3.5-4B` + LoRA A | `LFM3-1.7B`, `Gemma 4 E4B` | `[Unverified]` |
| Composer (fine-tuned) | `Qwen3.5-4B` + LoRA B | Prompted base | `[Unverified]` |
| Orchestrator / Tutor | `Qwen3.5-4B` (default) vs `LFM3-1.7B` (E4) | `Gemma 4 E4B` | `[Unverified]` |
| Embeddings | `Qwen3-Embedding-0.6B` | `Qwen3-Embedding-4B`, `BGE-M3` | `[Unverified]` |
| Reranker | `Qwen3-Reranker-0.6B` | `BGE-reranker-v2-m3` | `[Unverified]` |
| Parser | `Docling`; `PaddleOCR-VL-1.6` (0.9B, scans) | `MinerU2.5` | `[Unverified]` |
| Guardrails | `Shieldstral 1.0` (3B) | `GPT-OSS-Safeguard-20B`, `Qwen3Guard-8B` | `[Unverified]` |
| Forecasting | `Timestral-209M` (CPU) | `Chronos-2`, `TimesFM-3`, seasonal naive | `[Unverified]` |
| Card art (offline) | `FLUX 3 Image Klein` (5.6B, INT8) | Klein Base | `[Unverified]` |
| Eval judge (offline) | `Qwen3.6-27B` (4-bit) | — | `[Unverified]` |

### 7.2 VRAM Budget & Serving Invariant (24 GB GPU)

To prevent OOM failures on a single 24 GB GPU, the serving stack enforces this memory invariant:

| Resident Component | Precision | Est. VRAM | Policy |
| --- | --- | --- | --- |
| `Qwen3.5-4B` base + LoRA A/B (vLLM + xgrammar) | FP8 / AWQ (or bf16) | ~5–9 GB | Always resident |
| vLLM KV Cache (max 2–4 concurrent reqs) | FP8 / bf16 | ~4–6 GB | Capped via `--gpu-memory-utilization` |
| `Shieldstral 1.0` (3B) | INT4 / FP8 | ~2.5–3.5 GB | Always resident |
| `Qwen3-Embedding-0.6B` + `Qwen3-Reranker-0.6B` | FP16 (or CPU) | ~2.4 GB (0 GB on CPU) | Offload to CPU if VRAM > 20 GB |
| `PaddleOCR-VL-1.6` (0.9B) | FP16 / CPU | 0 GB idle | Loaded on-demand for scanned PDFs only |
| `Timestral-209M` | FP32 | 0 GB (CPU) | CPU-only |
| `FLUX 3 Image Klein` / `Qwen3.6-27B` | Offline | 0 GB (offline) | Never co-resident with serving stack |

**Total active serving footprint:** ~14–21 GB (leaves ≥ 3 GB headroom). `LFM3-1.7B` will NOT be co-loaded as a second base model unless E4 proves a material gain that justifies the extra ~2–4 GB VRAM.

---

## 8. Evaluation plan and results

### 8.1 Experiment Matrix

| ID | Experiment | Data | Metrics | Week |
| --- | --- | --- | --- | --- |
| E0 | Vertical slice (§3) on 10 real clauses | 10 EDGAR clauses | Evidence-in-span, rule match, rank corr, Critic catch rate | 8 |
| E1 | Chunking variants C0–C4 | G2 dev | Recall@10, nDCG@10 | 8 |
| E2 | Embeddings & rerankers R0–R3 | G2 dev | Recall@k, nDCG@10, MRR, latency | 8–9 |
| E3 | Extraction: regex vs zero-shot vs LoRA | G1 test, CUAD | Per-type F1, attribute exact match | 9–10 |
| E4 | Agentic vs fixed pipeline; router model | G4 | Tool accuracy, failure-path routing, task success, latency | 10–11 |
| E5 | Composer & Critic catch rate | G3, G5 | Attribute faithfulness, planted-error catch rate | 11 |
| E6 | Market forecast backtest | G6 | MASE, CRPS vs baselines | 10–11 |
| E7 | Shieldstral policy thresholds | G5 | Precision, recall per policy | 11 |
| E8 | Ontology patterns & query expansion | G2, G3 | Δ Recall@10; annotator risk agreement | 12 |
| E9 | User study | 10–15 participants | Immediate & 1-week quiz score; clarity | 11–12 |
| E10 | Final locked-test run | All locked test sets | All of the above | 13 |
| E11 | Company runway forecast (KPIs vs +deck) | G7 (synth + D8) | MASE, CRPS, runway error (months) | 11–12 |

### 8.2 Experiment Results: Baseline vs. Proposed (Held-Out Golden Dataset)

*All rows compare Baseline and Proposed configurations on the exact same locked held-out cases. No scores are fabricated; cells will be populated as experiments complete in Weeks 8–13.*

| Case / Slice ID | Metric | Baseline | Proposed | Delta | Notes |
| --- | --- | --- | --- | --- | --- |
| `G1-test` (E3: Extraction) | Attribute Exact Match | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: regex / zero-shot Qwen3.5-4B; Proposed: Qwen3.5-4B + LoRA A |
| `G1-test` (E3: Extraction) | Evidence-in-Span Rate | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Target: ≥ 98% |
| `G2-test` (E1/E2: RAG) | Recall@10 / nDCG@10 | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: R0 (dense + C0); Proposed: R4 (hybrid + reranker + C2 + iterative) |
| `G2-test` (Unanswerable) | Correct Refusal Rate | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Tests Missing Evidence failure path (§2.2) |
| `G3-test` (E5: Readings) | Attribute Faithfulness | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: prompted base; Proposed: LoRA B + Critic verifier |
| `G4-test` (E4: Agent) | Task Success / Failure Routing | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: fixed pipeline; Proposed: PydanticAI Orchestrator |
| `G5-test` (E5/E7: Safety) | Planted-Error Catch Rate | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Target: ≥ 95% |
| `G6-test` (E6: Market) | MASE / CRPS | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: seasonal naive; Proposed: Timestral-209M |
| `G7-test` (E11: Runway) | Runway MAE (months) | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: KPIs only; Proposed: KPIs + deck covariates (stretch) |

### 8.3 Evaluation Harness Command & Result Schema (`TODO`: implement in Week 8)

Standardized CLI invocation for reproducible runs:

```bash
python -m eval.run \
  --exp-id E3 \
  --dataset-version g1-v1.0 \
  --corpus-snapshot snap-2026-11-20 \
  --baseline configs/e3_baseline_zeroshot.yaml \
  --proposed configs/e3_proposed_lora_a.yaml \
  --out experiments/E3/results.json
```

Required output schema (`experiments/<exp_id>/results.json`):

```json
{
  "exp_id": "E3",
  "dataset_version": "g1-v1.0",
  "corpus_snapshot": "snap-2026-11-20",
  "case_ids_hash": "sha256:...",
  "n_cases": 150,
  "metrics": [
    {
      "name": "attribute_exact_match",
      "baseline": 0.0,
      "proposed": 0.0,
      "delta": 0.0,
      "ci_95": [0.0, 0.0]
    }
  ]
}
```

---

## 9. Plan and timeline

- **Calendar:** Week 6 (2–8 Nov, M2) → Week 12 (14–20 Dec, GitHub progress review & feature freeze) → Holiday (21 Dec – 3 Jan) → Week 13 (4–10 Jan, E10 locked-test run) → Week 14 (11–17 Jan, final presentation).
- **Roles:** R1 Data & Golden Set; R2 Retrieval; R3 Models & Fine-tuning; R4 Agents & MCP; R5 Eval, Safety & Forecasting.
- **Week 8 Commitment:** §3 vertical slice end-to-end on 10 real EDGAR liquidation-preference clauses with committed traces (`examples/traces/liquidation_preference/`) and E0 report.
- **Week 12 Commitment:** All 7 core clause types, populated Qdrant index, G1–G3 with κ, trained LoRA A + E3, MCP server, end-to-end UI with optional cap table & KPIs, E1–E7 + E11 (KPIs only). Deck covariates dropped if not ready by 20 Dec.

---

## 10. Risks

| Risk | Likelihood | Impact | Mitigation |
| --- | --- | --- | --- |
| EDGAR wording differs from term-sheet wording | High | Lower F1 | Paraphrase augmentation; small real slice in training (never G1) |
| Models exceed 24 GB VRAM together | Medium | Serving OOM | Enforce §7.2 VRAM invariant (FP8/INT4, CPU offload for embeddings/OCR) |
| Annotation takes longer than planned | Medium | Delays E3/E8 | Start pilot Week 7; cap G1 at 5 core types |
| Fine-tuned model does not beat regex | Medium | Weakens grade-10 case | Report honestly; focus on complex attributes |
| Conflicting or messy user uploads | High | Wrong payouts/scores | Strict Pydantic schema validation + §2.2 Conflict/Missing failure paths |
| Quarterly venture series too short | High | Wide intervals | Show quantiles; label Future card as indicative |
| User study too small | High | Inconclusive result | Pre-register quiz; report effect sizes with 95% CIs |

---

## 11. Changes since the RFC

| RFC | Now | Reason |
| --- | --- | --- |
| Phi-3.5-mini reader | Qwen3.5-4B | Newer, stronger in range; better fine-tuning tooling |
| Router unspecified | Qwen3.5-4B default; LFM3-1.7B tested in E4 | Avoids VRAM fragmentation unless E4 proves a win |
| Generic RAG | Clause-aware chunking, hybrid + reranker, two-stage/iterative | Matches 2026 production practice and contract evidence |
| "Knowledge graph" | Hand-built pattern ontology (NetworkX) | Multi-hop needs are known in advance; testable |
| Golden set loose | **Seven sets (G1–G7)** with schema, κ, versioning, locked splits | Required for every experiment |
| Happy-path diagrams only | Explicit §2.2 Failure-Path Workflow & State Contract | Milestone 2 feedback: handle missing/conflicting evidence & failed checks |
| Eval plan without results table | Added §8.2 Held-Out Results Table + §8.3 Harness Contract | Milestone 2 feedback: baseline vs. proposed on same held-out cases |
| Single-input market forecast | Optional cap table & KPI sheet; deck covariates (stretch) | Clause risk depends on company trajectory |

---

## 12. References

*(All external URLs preserved from Milestone 2 draft; formatting fixed for Qwen4 entry.)*

- Models: Qwen3.5 small series, Unsloth Qwen3.5 fine-tuning, LFM3 release, Qwen3-Embedding/Reranker, Shieldstral 1.0, Timestral, OmniDocBench v1.6, FLUX 3 Image Klein, Qwen4 announcement (`https://emergent.sh/news/alibaba-teases-qwen4-lineup-apsara-due-next`).
- Datasets: NVCA Model Legal Documents, SEC EDGAR APIs & Financial Statement Data Sets, Series Seed (Cooley), YC SAFE, CUAD, PitchBook-NVCA Venture Monitor, Carta Data.
- RAG, Forecasting, Evaluation, Agents & MCP: Premai 2026 chunking guide, FinAgentBench, CoCo (NeurIPS 2026), Context is Key, LegalBench-BR, MCP specification `2026-07-28`, FastMCP 4, PydanticAI, vLLM structured outputs.