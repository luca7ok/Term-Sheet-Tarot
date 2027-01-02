# LoRA A training data

One file, `data/synthetic/lora_a.jsonl`, which git ignores. It trains one narrow extractor (W2-16). It is never test data.

Training permission: not confirmed

The commands that call Claude refuse to run until the line above starts with `Training permission: confirmed`. Add who confirmed it, when, and for which account.

## Terms

Read on 2027-01-02. They do not clearly settle this use, so nobody may call Claude for this data yet.

- [Commercial Terms](https://www.anthropic.com/legal/commercial-terms), effective 2025-06-17, section D.4: no access to the services to build a competing product, "including to train competing AI models".
- [Help article](https://support.claude.com/en/articles/12326764-can-i-use-my-outputs-to-train-an-ai-model), dated 2026-03-16: lists information extraction as a permitted use. It also lists using outputs as training targets as prohibited, and mentions written permission.

The question for Anthropic has two parts: training on clauses that Claude reworded, and training on labels that Claude wrote.

## Sources

| `source` | Made from | Model | `seed` | `document_id` |
| --- | --- | --- | --- | --- |
| `synthetic` | `export-sft` (W2-15) | none | below 100000 | synthetic document |
| `reworded` | The same clauses, in other words | Claude Sonnet | below 100000 | synthetic document |
| `real` | SEC EDGAR exhibits | Claude Opus | null | EDGAR filing |

A reworded row keeps the values of its source clause. Claude supplies only the wording and the quotes. A row is dropped, never repaired, if a quote or value fails the extraction checks, or if a second reading finds an attribute that the source does not state.

Real rows never come from a G1 or G3 filing. The export compares ids and the text of the whole filing, and stops on a match. Two more checks run when the clauses are chosen, because a company can file an amended copy under a new id. They compare runs of 8 words, without numbers. A filing or a clause that shares 70% of them with one G1 or G3 filing is dropped and counted. Between different companies in G1, two filings share at most 55%. Filings that the injection screen flags are left out.

## Build

```
uv run python -m tarot.synthetic export-sft --n 3000
uv run python -m tarot.synthetic reword --per-type 4 --out data/synthetic/trial.jsonl   # read these first
uv run python -m tarot.synthetic reword
uv run python -m tarot.synthetic label-real <folder of filings> --g3-dir <folder of G3 filings>
uv run python -m tarot.synthetic export-mixed
uv run python -m tarot.synthetic export-mixed --check
```

`label-real` needs the Shieldstral server. A run that stops can be started again: it reuses its batch.

## Counts

<!-- counts:start -->
Not built yet.
<!-- counts:end -->

## Spot check of the real labels

`label-real` writes a random sample to `real.spot_check.csv`. One team member checks it.

Not done yet. Record here who checked, how many labels, and how many were wrong.
