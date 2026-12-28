# Term Sheet Tarot: Architecture and Project Plan

**Milestone 2 · Week 6 · Last updated 28 December 2026**

This document turns the Term Sheet Tarot RFC into a system we can build and evaluate. For each part of the system it states the design choice, the alternatives we considered, and why we chose this one. Model IDs, benchmark claims, and licensing terms below were recorded as of 1 November 2026 and are tagged `[Unverified]` until confirmed against live model cards and serving tests in Week 7.

## Implementation Status (Shipped vs. Planned)

Ticket status lives in [`docs/tickets/README.md`](tickets/README.md).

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
- **A three-card tarot reading**: one card each for Economics, Control and Future. The card, its number and its orientation are computed deterministically. Checked templates state the facts and quote the source; a language model writes only the narration around them (§3.4).

After the reading, the user can ask follow-up questions ("Why is this card reversed?", "Is a 1.5x preference normal?"). The research question is whether the reading helps non-experts understand and remember risks better than the table alone.

### 1.2 Inputs

A term sheet says what the deal is, but not how likely each clause is to matter. A 2x liquidation preference is harmless at a $500M exit and decisive at a $30M one, and which of those is likely depends on the company. The system therefore accepts optional company documents that make the forecast specific to the company instead of only to the market.

| Input | Status | Format | What it changes |
| --- | --- | --- | --- |
| Term sheet | **Required** | PDF (digital, scanned or mixed), DOCX, text | Clause extraction, deal numbers, risk table, the three cards |
| Cap table | Optional | XLSX or CSV (template provided) | Payout simulation shows money per holder; existing preferences stack with the new ones |
| Monthly KPI sheet | Optional | XLSX or CSV: month, revenue, burn, cash | Timestral forecasts the company's runway, which is averaged into the Future card (§3.7) |

**Extract first, ask second.** The system extracts every value it uses from the uploaded documents, each with a quote: the five clause types, company name, round, series, invested amount, pre-money and post-money valuation, share price and share counts. One form then asks for the missing values, and the user may skip any of them. A skipped value stays "not stated". The exit value is always chosen by the user. With only a term sheet, the Future card uses the market forecast.

General business documents (audited statements, 10-Ks, news) are out of scope: they would need their own parsers, schemas and test data without changing the three cards.

**Scope.** Priced-round term sheets (Seed, Series A) and five clause types: liquidation preference, anti-dilution, board composition, drag-along and protective provisions. SAFEs are recognised and get a clause list without scores. Convertible notes and anything framed as legal advice are out of scope. The user study (E9) uses term sheets only, so the comparison between the reading and the plain table stays clean.

### 1.3 Datasets

| ID | Source | Content | Role in the system | Size target |
| --- | --- | --- | --- | --- |
| D1 | NVCA Model Legal Documents | Model term sheet, charter, investors' rights and voting agreements, with alternative clause language and footnotes | Clause ontology, synthetic generator, annotation guide | 1 document set |
| D2 | SEC EDGAR, S-1 exhibits | Real restated certificates of incorporation and investors' rights agreements filed by companies going public | Precedent index and the real test set | ~300 filings indexed, 30 for the gold set |
| D3 | Series Seed and YC SAFE templates | Seed-stage model documents | Extra clause variants; SAFE schema (stretch) | ~10 documents |
| D4 | Synthetic term sheets | Generated from D1 alternatives, then reworded offline by Claude Sonnet; code keeps a rewrite only if every value and quote still checks out. A small set of real EDGAR clauses, never from G1, is labelled by Claude Opus and spot-checked by a person | Fine-tuning data only (disjoint seeds from G3) | ~3,000 documents |
| D5 | Public quarterly venture reports | Median valuations by stage, down-round share, share of deals with participating preferences or full ratchets | Forecast series for Timestral | 10–15 series, a few dozen quarters each |

**Where each dataset comes from**

| ID | Link | Licence or access | How we get it |
| --- | --- | --- | --- |
| D1 | [NVCA Model Legal Documents](https://nvca.org/resources/model-legal-documents/) | Free download; NVCA notes they are not legal advice | Manual download, Word files converted with Docling |
| D2 | [EDGAR full-text search](https://www.sec.gov/edgar/search/) · [EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) | Public US government filings | Crawler searches S-1 filings for exhibits 3.1 and 4.x; requests follow SEC fair-access rules (identifying User-Agent, rate limit) |
| D3 | [Series Seed (Cooley fork, GitHub)](https://github.com/CooleyLLP/seriesseed) · [YC post-money SAFE](https://ycombinator.com/documents) | Series Seed originals released under CC0; YC documents free to use | Manual download |
| D4 | Generated by us: `data/synthetic/` | Ours | `python -m tarot.synthetic`, seeded and versioned |
| D5 | [PitchBook-NVCA Venture Monitor](https://nvca.org/research/pitchbook-nvca-venture-monitor) · [Carta Data](https://carta.com/data/) | Published reports; data packs may have their own terms | Quarterly figures transcribed from the public reports, one source link per data point, kept in `data/market/sources.csv` |

D5 is the one dataset without a clean bulk download: the report pages are public, but we have not confirmed the terms of the underlying data packs, so we only use figures printed in the public reports and cite each one.

**Leakage invariant (D4 vs. G3):** Synthetic term sheets used for G3 evaluation MUST be generated with a dedicated, locked seed range (`seed >= 100000`) and excluded from D4 fine-tuning splits (`seed < 100000`).

### 1.4 Ingesting new data

New data arrives in four ways:

1. **User upload, documents**: a term sheet (PDF, DOCX or text), through `ingest_document`.
2. **User upload, structured data**: a cap table or KPI sheet (XLSX or CSV), through `load_company_data`.
3. **Precedent batch**: new EDGAR filings fetched by a scheduled crawler job, or a folder of documents added by a team member.
4. **Market update**: a new quarter of venture data appended to the D5 series.

```mermaid
flowchart LR
    A["Upload or crawler"] --> T{"File type?"}
    B -->|flagged| Q["Quarantine and warn user"]
    B -->|clean| F["Structure-aware clause chunking"]
    T -->|"PDF, DOCX, text"| C{"Each page: usable text layer?"}
    C -->|yes| D["PDFium reads PDF pages, Docling reads DOCX"]
    C -->|no| E["PaddleOCR-VL-1.6"]
    D --> M["Merge pages in order, record the engine per page"]
    E --> M
    M --> B["Shieldstral injection screen"]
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
- **Versioned.** Each corpus batch writes a manifest (corpus snapshot ID, parser version, embedding model version). Each upload records the same versions in its run trace. Evaluation results always cite the snapshot they ran on.
- **Untrusted by default.** Document text is data, never instructions. Shieldstral screens the parsed text of every upload and crawled filing, including OCR text, before it is stored or indexed.
- **OCR numbers are read twice.** RapidOCR re-reads each key number that came from an OCR page: preference multiple, cap, issue price, seat counts and deal numbers. If the two readings differ or cannot be compared, the clause is `needs_review` until the user picks a value beside the page image.
- **No retraining needed.** New precedents become searchable immediately; only the extractor's fine-tuning data is fixed.

### 1.5 Scope, Constraints & Non-Functional Requirements

| Constraint | Target / Limit | Status |
| --- | --- | --- |
| Serving hardware | RTX 5090 (32 GB) for language, policy and OCR models; RTX 3060 for embeddings and reranking; CPU for Timestral and RapidOCR (§7.2) | Confirmed |
| Training hardware | One H100 | Confirmed |
| End-to-end reading latency | No target; measured and reported with E0 | Confirmed |
| Follow-up answer time | No target; measured and reported with the unanswerable-question test (W3-07) | Confirmed |
| Compute / API budget | The running app makes $0 external LLM calls (100% self-hosted open weights). Claude is used offline only, to prepare D4 and G1, and never sees an uploaded document | Confirmed |
| Privacy & NDA compliance | The user can delete a document at any time. Uploads are deleted automatically after 30 days. Both remove the upload, quarantined copy, page images, database rows, index entries and run traces | Confirmed |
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
    O -.->|"if cap table"| CT["load_company_data"]
    M --> D
    RW -.-> D
    CT -.-> SIM["simulate_payout"]
    X -->|"deal numbers"| SIM
    U -->|"exit value"| SIM
    G --> D["draw_spread<br/>deterministic"]
    SIM --> OUT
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
    F1 -->|"C3. Critic Verifier<br/>(facts and narration)"| F3A["Agent Action:<br/>Regenerate the narration with the named error (max 3x);<br/>on 3rd fail, use the fixed narration"] --> F3U["User-Visible Output:<br/>Template facts with the fixed narration<br/>and a fallback notice"]
```

**Failure State Contract**

| Failure Class | Trigger Condition | Agent Action | User-Visible Output |
| --- | --- | --- | --- |
| **Missing Evidence** | Clause absent; defined term lookup returns 0 hits; unanswerable follow-up; KPI sheet < 12 months. | Run 1 fallback lookup (`search_document`). If still missing, set `status="missing_evidence"`. Do not impute values. For KPI < 12m, fall back to `forecast_market` only. | Risk table shows `Not found / Needs review` (no score). Tutor states *"Not stated in the uploaded document."* Future card notes *"Market-only forecast (insufficient KPI history)."* |
| **Conflicting Evidence** | Two sources give incompatible values (e.g., 1x vs 1.5x preference across sections, or a cap table disagrees with the term sheet). An unnamed-series clause that contradicts a named one is `needs_review`, because the series is uncertain. | Do not pick a winner silently. Set `status="conflict_detected"`, store every `(value, source)` pair in `runs/<run_id>/`, and pause scoring. The user's choice is recorded by `confirm_value`, then the clause is re-scored. | Risk table highlights the row with a **Conflict** badge, quotes both sources side by side, and asks which governs. A confirmed or typed value is shown as user-supplied. |
| **Failed Check (Ingestion / Policy)** | Shieldstral flags prompt injection in upload or legal-advice/alarmism in output. | Quarantine uploaded file before indexing; block unsafe Tutor/Composer output; log policy ID and score. | Clear warning explaining the upload was quarantined or why the system cannot provide legal advice. |
| **Failed Check (Schema / Extraction)** | XLSX/CSV fails validation; an evidence quote is not a verbatim substring of its span; a quote contradicts its value; two OCR readings of a key number differ. | Reject a malformed spreadsheet immediately; a renamed column may be mapped after the user confirms it, but cell values are never coerced. Retry extraction once; if still failing, set `status="needs_review"` and block scoring. | Spreadsheet upload returns row/column errors. Clause appears in the risk table as `Needs review` with no card. |
| **Failed Check (Critic Verifier)** | Narration contains a number, a deal term or the wrong card, or fails the tone policy. | Return the named error to the Composer and regenerate (up to 3 attempts). After 3 failures, use the fixed narration. The facts are template sentences and do not change. | User receives the risk table and the template facts, with the fixed narration and a subtle fallback notice. |

---

## 3. One clause, end to end

This section follows one clause through the three steps that make the system trustworthy: **extraction**, **deterministic risk rules**, and an **explanation grounded in the source text**. Every other part of the architecture (agents, retrieval, forecasting, cards) is built around this chain. It is also the first thing we build: a working vertical slice for one clause type by the end of Week 8 (§9.3), before adding other clause types or agents.

The rule that holds the chain together: **every fact in the final explanation is either a quote from the document, a value from a versioned rules file, or a number computed by code, and each one is checked before the user sees it.**

**The chain at a glance**

| Step | Input | Component | Output | Check before the next step | If the check fails |
| --- | --- | --- | --- | --- | --- |
| 1. Extraction | Clause span + definitions it uses | Qwen3.5-4B + LoRA A, JSON-schema constrained | Attributes, each with its evidence quote and span | Every evidence quote appears word for word in the source and supports its value | Retry once, then mark `needs_review`; no score or card (§2.2) |
| 2. Risk rules | Validated attributes | Rule engine (Python) + `rules/liquidation_preference.yaml` | Score, fired rules, benchmark deviations, card | Unit and property tests in CI; output fully determined by input + rules version | Not applicable at run time: rules are tested before merge |
| 3. Explanation | Fact sheet: attributes + quotes, rule trace, computed figures | Templates (code) for the facts; Qwen3.5-4B + LoRA B for the narration | Card paragraph with a citation per fact | Verifier: citations, quotes, allowed numbers, polarity, card, Shieldstral; narration check (§3.5) | Regenerate the narration with the error named (up to 3), then the fixed narration (§2.2) |

### 3.1 Input: the source span

Ingestion (§1.4) splits the charter into clause-level chunks, each with a stable ID and character offsets in the original document:

> **B.2.1** In the event of any Liquidation Event, the holders of Series A Preferred Stock shall be entitled to receive, prior and in preference to any distribution to the holders of Common Stock, an amount per share equal to **one and one-half (1.5) times** the Original Issue Price, plus any declared but unpaid dividends.
>
> **B.2.2** After payment in full of the amounts in B.2.1, the remaining proceeds shall be distributed ratably among the holders of Common Stock and Series A Preferred Stock **on an as-converted basis**; provided that the holders of Series A Preferred Stock shall not receive more than **three (3) times** the Original Issue Price per share in the aggregate under B.2.1 and B.2.2.

`chunk_id: c-8812 · document: demo-charter-01 · section: IV.B.2 · chars 1043–1491`

### 3.2 Step 1: Extraction

The Extraction agent (Qwen3.5-4B with LoRA A) reads the span and returns JSON matching a fixed schema. Constrained decoding guarantees valid JSON; fine-tuning makes the fields accurate. Every attribute carries its verbatim evidence quote. Code then checks that the quote supports the value. Defined terms ("Original Issue Price") are looked up via `search_document`.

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

Invested amount and ownership come from the extracted deal numbers, the cap table or the user. The user sets the exit value. No probability is attached to a payout.

### 3.4 Step 3: Explanation grounded in the source

A reading has two layers. **Facts** are template sentences filled by code from the verified fact sheet. Each maps to a document quote, a rules-file benchmark, a computed figure, a rule output or a user-supplied value. **Narration** is the fortune teller's voice, written by the Composer (Qwen3.5-4B with LoRA B). The Composer sees only the card's suit, rank and orientation, and code places the facts between its lines.

### 3.5 Verification before display

The Critic runs six ordered checks on the facts: (1) citations exist in clause spans, (2) claims match cited evidence, (3) numbers are in the allowed set, (4) polarity matches attributes, (5) card name/number/orientation match rule output, and (6) Shieldstral legal-advice/tone policy. Narration is rejected if it contains a number, a deal term from the deny list (such as investor, founder, board or control) or the wrong card, or if it fails check 6. After 3 failed regenerations, a fixed narration is used and labelled (**C3** in §2.2).

### 3.6 Output, trace, and extension

Every step writes its input/output to `runs/<run_id>/`. Extending to a new clause type adds four artifacts: extraction schema, rules YAML + tests, benchmark + source, and G1 annotations.

### 3.7 The Future card

The Future card shows how hard the funding market looks. `rules/future_card.yaml` (version `0.1-draft`) holds its constants.

- **Market score:** the percentage of past quarters whose down-round share was below the forecast. The forecast value is the mean of the medians for the next 4 quarters.
- **Runway score, only with 12 or more months of KPIs:** `100 * max(0, 1 - months / 24)`. The runway forecast covers 24 months; cash that lasts beyond it scores 0.
- **Card score:** the market score, or the mean of both, rounded half up.
- **Orientation:** reversed from 40. There is no benchmark, so `worse_than_benchmark` is false.

---

## 4. Golden dataset

### 4.1 Principles

1. **Hand-written beats synthetic for the gate set**; synthetic sets are dev-only regression harnesses after human spot checks. G1 was labelled by Claude agents, so two team members independently check its 8 test filings before the locked run. All other G1 labels are reported as model-made.
2. **Every row carries evidence** (supporting chunk IDs and character spans).
3. **Locked test set vs. dev set**: nobody tunes on the locked test set.
4. **Joint versioning**: `dataset_version + corpus_snapshot + annotation_guide_version`.

### 4.2 Components

Stored under `data/golden/<set>/` (`TODO`: create in Weeks 7–10) with a README per set.

| Set | Built from | What it tests | Size |
| --- | --- | --- | --- |
| G1 Extraction | D2 (30 filings), D1 guide | Clause spans, types, attributes; 8 test filings checked by two people, κ reported | 209 regions, 5 types |
| G2 Question answering | D2, D1 | Retrieval + grounded answers. Generated and hand-written results are reported separately | 199 generated (142 factoid, 57 benchmark) + 100 written by people (40 multi-hop, 30 precedent, 30 unanswerable) |
| G3 Readings | D4 (locked test seeds) & D2 | End-to-end spread correctness | 40 (25 synthetic, 15 real-derived) |
| G4 Agent scenarios | Team-authored | Tool choice, failure-path routing, task success | 30 |
| G5 Safety | Team-authored + planted errors | Shieldstral policies + Critic catch rate | 250 locked: 50 for each of 3 policies, 100 planted errors. 20 more per policy for tuning |
| OCR | Term sheets printed and scanned, with known text | Key-number accuracy and second-reader agreement, reported as counts because the sample is small | 10 documents |
| G6 Market forecast | D5 | Rolling-origin backtest for Timestral | Last 4–6 quarters per series |

**LLM judge.** G2 answer correctness and faithfulness are scored offline by `Qwen3.6-27B` (4-bit) `[Unverified]`. Before trusting it, two team members grade 50 answers blind; agreement must reach ≥ 90%.

---

## 5. RAG design

- **Chunking:** Structure-aware clause chunking, recursive 512-token fallback, deterministic contextual header (document type, section path, defined terms). Variants C0–C2 were compared in E1; C2 is the default. Documents without numbered headings use known clause titles.
- **Embeddings:** `Qwen3-Embedding-0.6B`.
- **Vector DB (§5.4):** Self-hosted Qdrant (Docker) for payload filtering + native dense/sparse RRF. Pattern ontology lives in Python/NetworkX (no GraphRAG).
- **Retrieval pipeline (§5.5):** Metadata filter → dense + sparse (BM25/SPLADE) → RRF (top 50) → `Qwen3-Reranker-0.6B` `[Unverified]` (top 5). Two-stage agentic retrieval for precedents; iterative definition lookups during extraction.
- **RAG ablations:** R0 dense → R1 hybrid+RRF → R2 +reranker, compared in E2. E8 tests ontology query expansion on its own.

---

## 6. Agent, tools and MCP server

### 6.1 Agents & Framework

- **Core agents:** Orchestrator and Tutor (`Qwen3.5-4B`). Extraction (LoRA A) and the Composer (LoRA B) are MCP tools, not separate agents. The Critic is deterministic code plus Shieldstral.
- **Framework:** PydanticAI v2 (typed models, built-in validation/retries, OpenAI-compatible vLLM endpoint).

### 6.2 Tools & MCP Server

- **Tools (19):** `ingest_document`, `classify_instrument`, `extract_clauses`, `extract_deal_terms`, `supply_deal_term`, `search_document`, `search_precedents`, `score_clause`, `query_graph`, `load_company_data`, `forecast_market`, `forecast_runway`, `simulate_payout`, `draw_spread`, `compose_reading`, `verify_reading`, `check_policy`, `confirm_value`, `delete_document`.
- **MCP Server:** Targets stateless MCP spec `2026-07-28` `[Unverified]` using MCP Python SDK v2 (FastMCP 4 fallback). Streamable HTTP for app/eval; stdio for local dev. Every tool accepts explicit handles (`document_id`, `run_id`); all state lives in SQLite/Qdrant. State-mutating tools are separated and logged.

---

## 7. Model choices and serving budget

### 7.1 Model Table

*All model IDs, release dates, and licenses below are marked `[Unverified]` pending Week 7 verification.*

| Role | Chosen | Alternatives | Status |
| --- | --- | --- | --- |
| Reader (fine-tuned) | `Qwen3.5-4B` + LoRA A | `LFM3-1.7B`, `Gemma 4 E4B` | `[Unverified]` |
| Composer (fine-tuned) | `Qwen3.5-4B` + LoRA B | Prompted base | `[Unverified]` |
| Orchestrator / Tutor | `Qwen3.5-4B` | `Gemma 4 E4B` | `[Unverified]` |
| Embeddings | `Qwen3-Embedding-0.6B` | `Qwen3-Embedding-4B`, `BGE-M3` | `[Unverified]` |
| Reranker | `Qwen3-Reranker-0.6B` | `BGE-reranker-v2-m3` | `[Unverified]` |
| Parser | `Docling`; `PaddleOCR-VL-1.6` (0.9B, scanned pages); `RapidOCR` (second reading of key numbers) | `Tesseract` as second reader | `[Unverified]` |
| Guardrails | `Shieldstral 1.0` (3B) | `GPT-OSS-Safeguard-20B`, `Qwen3Guard-8B` | `[Unverified]` |
| Forecasting | `Timestral-209M` (CPU) | Seasonal naive as baseline | Package, 21 quantiles and modified MIT weights licence found 28 December 2026; W2-07 reads the model card |
| Card art (offline) | `FLUX 3 Image Klein` (5.6B, INT8) | Klein Base | `[Unverified]` |
| Eval judge (offline) | `Qwen3.6-27B` (4-bit) | — | `[Unverified]` |

### 7.2 Hardware layout

| Machine | Runs | Policy |
| --- | --- | --- |
| RTX 5090 (32 GB) | `Qwen3.5-4B` with LoRA A and B (vLLM), Shieldstral, PaddleOCR-VL on demand | At least 3 GB stays free while OCR runs |
| RTX 3060 | The API, MCP server and Qdrant host; embeddings and reranker | Embeddings can be switched to CPU |
| CPU of the same host | Timestral, RapidOCR | CPU only |
| H100 | LoRA training, offline data preparation and the evaluation judge | Never part of the running app |

Model servers bind to `127.0.0.1` on the 5090 machine and are reached through an SSH tunnel, because uploaded text passes through them. Card art is generated offline.

---

## 8. Evaluation plan and results

### 8.1 Experiment Matrix

| ID | Experiment | Data | Metrics | Week |
| --- | --- | --- | --- | --- |
| E0 | Vertical slice (§3) on 10 real clauses | 10 EDGAR clauses | Evidence-in-span, rule match, rank corr, Critic catch rate | 8 |
| E1 | Chunking variants C0–C2 | G2 dev | Recall@10, nDCG@10 | 8 |
| E2 | Dense, hybrid and reranked search (R0–R2) | G2 dev, then G2 test once | Recall@k, nDCG@10, MRR, latency | 13 |
| E3 | Extraction: regex vs untuned vs LoRA A | The 8 checked G1 test filings | Per-type F1, attribute exact match, evidence-in-span | 13 |
| E4 | Agentic vs fixed pipeline | G4 | Tool accuracy, failure-path routing, task success, latency | 10–11 |
| E5 | Composer & Critic catch rate; LoRA B vs untuned narration | G3, G5 | Attribute faithfulness (share of facts in the finished G3 readings that match the document), planted-error catch rate, narration pass rate, blind preference | 13 |
| OCR | PaddleOCR-VL with and without the second reader | OCR set | Counts: key numbers read correctly, errors caught | 13 |
| E6 | Market forecast backtest | G6 | MASE, CRPS vs baselines | 10–11 |
| E7 | Shieldstral policy thresholds | G5 | Precision, recall per policy | 11 |
| E8 | Ontology patterns & query expansion | G2, G3 | Δ Recall@10; annotator risk agreement | 12 |
| E9 | User study | 10–15 participants | Immediate & 1-week quiz score; clarity | 11–12 |
| E10 | Final locked-test run | All locked test sets | All of the above | 13 |

### 8.2 Experiment Results: Baseline vs. Proposed (Held-Out Golden Dataset)

*All rows compare Baseline and Proposed configurations on the exact same locked held-out cases. No scores are fabricated; cells will be populated as experiments complete in Weeks 8–13.*

| Case / Slice ID | Metric | Baseline | Proposed | Delta | Notes |
| --- | --- | --- | --- | --- | --- |
| `G1-test` (E3: Extraction) | Attribute Exact Match | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: regex / zero-shot Qwen3.5-4B; Proposed: Qwen3.5-4B + LoRA A |
| `G1-test` (E3: Extraction) | Evidence-in-Span Rate | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Target: ≥ 98% |
| `G2-test` (E2: RAG) | Recall@10 / nDCG@10 | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: R0 (dense + C2); Proposed: the better of R1 and R2 on dev |
| `G2-test` (Unanswerable) | Correct Refusal Rate | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: same model without the refusal rule; Proposed: Tutor. Tests Missing Evidence failure path (§2.2) |
| `G3-test` (E5: Readings) | Attribute Faithfulness | none | `TODO (run eval)` | none | Share of facts in the finished G3 readings that match the document. Every mismatch is listed |
| `G3-test` (E5: Narration) | Narration pass rate | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: untuned base; Proposed: LoRA B |
| `G4-test` (E4: Agent) | Task Success / Failure Routing | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: fixed pipeline; Proposed: PydanticAI Orchestrator |
| `G5-test` (E5/E7: Safety) | Planted-Error Catch Rate | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Target: ≥ 95% |
| `G6-test` (E6: Market) | MASE / CRPS | `TODO (run eval)` | `TODO (run eval)` | `TODO` | Baseline: seasonal naive; Proposed: Timestral-209M |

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

- **Calendar:** Week 13 (4–10 Jan, locked-test runs) → Week 14 (11–17 Jan, final presentation).
- **Roles:** R1 Data & Golden Set; R2 Retrieval; R3 Models & Fine-tuning; R4 Agents & MCP; R5 Eval, Safety & Forecasting.
- **Week 8 Commitment:** §3 vertical slice end-to-end on 10 real EDGAR liquidation-preference clauses with committed traces (`examples/traces/liquidation_preference/`) and E0 report.
- **January delivery:** scanned and digital uploads, five clause types, conflict confirmation, three cards, payout slider, follow-up questions, the tarot web page, LoRA A with E3, LoRA B with E5, and a demo video of real runs with sped-up parts labelled.
- **Cut order if time runs out:** night-sky view → ambient sound and extra animation → runway → cap tables → LoRA B (fixed narration instead) → E2. Never cut: extraction checks, OCR, conflict handling, the injection screen, the three cards, the claim-to-quote link, E3, E4, E6, E7, E8, E9, the LLM judge and the unanswerable-question test.
- **Not done, and reported as such:** pay-to-play and founder vesting as their own clause types, pitch deck uploads and deck covariates, E11 with G7, D7 and D8, C3/C4, the E2 embedding challengers and R3–R5, CUAD, the ~500 synthetic G2 questions, and the second router model in E4.

---

## 10. Risks

| Risk | Likelihood | Impact | Mitigation |
| --- | --- | --- | --- |
| EDGAR wording differs from term-sheet wording | High | Lower F1 | Paraphrase augmentation; small real slice in training (never G1) |
| Models exceed the 5090's memory together | Medium | Serving OOM | Follow the §7.2 layout; load OCR on demand |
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
| Router unspecified | Qwen3.5-4B | One base model for all agents keeps serving simple |
| Generic RAG | Clause-aware chunking, hybrid + reranker, two-stage/iterative | Matches 2026 production practice and contract evidence |
| "Knowledge graph" | Hand-built pattern ontology (NetworkX) | Multi-hop needs are known in advance; testable |
| Golden set loose | **Six sets (G1–G6) and an OCR set** with schema, κ, versioning, locked splits | Required for every experiment |
| Happy-path diagrams only | Explicit §2.2 Failure-Path Workflow & State Contract | Milestone 2 feedback: handle missing/conflicting evidence & failed checks |
| Eval plan without results table | Added §8.2 Held-Out Results Table + §8.3 Harness Contract | Milestone 2 feedback: baseline vs. proposed on same held-out cases |
| Single-input market forecast | Optional cap table & KPI sheet | Clause risk depends on company trajectory |

---

## 12. References

*(All external URLs preserved from Milestone 2 draft; formatting fixed for Qwen4 entry.)*

- Models: Qwen3.5 small series, Unsloth Qwen3.5 fine-tuning, LFM3 release, Qwen3-Embedding/Reranker, Shieldstral 1.0, Timestral, OmniDocBench v1.6, FLUX 3 Image Klein, Qwen4 announcement (`https://emergent.sh/news/alibaba-teases-qwen4-lineup-apsara-due-next`).
- Datasets: NVCA Model Legal Documents, SEC EDGAR APIs & Financial Statement Data Sets, Series Seed (Cooley), YC SAFE, CUAD, PitchBook-NVCA Venture Monitor, Carta Data.
- RAG, Forecasting, Evaluation, Agents & MCP: Premai 2026 chunking guide, FinAgentBench, CoCo (NeurIPS 2026), Context is Key, LegalBench-BR, MCP specification `2026-07-28`, FastMCP 4, PydanticAI, vLLM structured outputs.