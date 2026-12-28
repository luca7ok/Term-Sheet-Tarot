# W1-03: Extract a liquidation preference from one span with checked evidence

**Status:** done

**What to build:** Given a clause span, the untuned Qwen model returns attributes with verbatim quotes. Code finds each quote in the source and rejects any that is not there.

## Files

- Create `src/tarot/llm.py`: a small client for an OpenAI-compatible endpoint, using the installed `httpx`
- Create `src/tarot/slice/__init__.py` if W1-01 has not
- Create `src/tarot/slice/extract.py`: `extract_span`
- Create `tests/test_extract.py`

## Read

From `docs/arhitecture.md`, read only: §3.2, and the Failed Check (Schema / Extraction) row of the §2.2 table.

## Rules

- Read `TAROT_LLM_URL` and `TAROT_LLM_MODEL` from the environment. The default URL is local. Never call an external LLM API.
- Send the attribute JSON schema for constrained decoding. The model returns values and quotes only. **Code** computes each evidence span, because models are unreliable at offsets.
- A quote must be an exact substring, including line breaks. Do not normalise whitespace or case to make it pass.
- On an invalid response or a quote that is not found: retry once, naming the error. If it fails again, return `needs_review` and keep only the attributes that passed.
- The span text goes in a delimited data block, and the prompt says it is data, not instructions.
- No LoRA here. The adapter is a model name change later.

## Edge cases and failure states to test

- [ ] `needs_review`: a non-verbatim quote twice gives `needs_review` after exactly 2 calls.
- [ ] A bad quote, then a good one, gives `ok` after exactly 2 calls. Good the first time makes 1 call.
- [ ] A quote that differs only in case, or in a newline versus a space, is rejected.
- [ ] An attribute the model omits stays null with no evidence. It is never defaulted.
- [ ] Evidence offsets satisfy `text[start:end] == quote`, including in a span that starts partway through the document.
- [ ] Endpoint timeout or HTTP 500 raises a clear error. It is not reported as `needs_review`.
- [ ] Tests use `httpx.MockTransport`. No test needs a GPU or network.

## Dependencies

**Blocked by:**

- [W0-02](W0-02-clause-contracts.md) Add the extracted-clause and failure-state contracts

**Blocks:**

- [W1-04](W1-04-locate-and-merge.md) Handle a missing clause and conflicting clauses
- [W1-12](W1-12-quote-supports-value.md) Check that a quote supports its value
- [W2-19](W2-19-serving.md) Serve the models on the inference machines

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
