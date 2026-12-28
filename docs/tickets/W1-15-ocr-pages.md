# W1-15: Read scanned pages with OCR

**Status:** ready-for-agent

**What to build:** A user can upload a scanned or mixed PDF. PDFium reads the pages with a text layer, PaddleOCR-VL reads the others, and the pages are merged in order.

## Files

- Create `src/tarot/ingest/ocr.py`
- Modify `src/tarot/ingest/parse.py`: route each page and merge
- Modify `src/tarot/schemas/`: record the engine used for each page
- Modify `src/tarot/mcp_server/server.py`: pass the OCR function through `Deps`
- Modify `.env.example`: `TAROT_OCR_URL`
- Create `tests/test_ocr_pages.py`; add a small scanned fixture in `tests/fixtures/`

## Read

From `docs/arhitecture.md`, read only: §1.4 (diagram and "Design rules for ingestion"), and the Failed Check (Ingestion / Policy) row of the §2.2 table.

## Rules

- PaddleOCR-VL-1.6 is `[Unverified]`. Read its model card first and confirm the request and output format.
- Inject the OCR function like the embedder. It is called over HTTP, so this ticket does not need W2-19 to merge.
- Reuse the page test from W1-10. Do not write a second one.
- Store which engine read each page, and each page's character range in the stored text.
- Keep an image of every OCR page beside the upload. W2-28 shows it to the user.
- The merged text, OCR pages included, goes through the injection screen before anything is stored.
- **Until W1-16 merges, every key number from an OCR page is `needs_review`.** Key numbers: preference multiple, cap, issue price, seat counts and deal numbers. Put this in one function that W1-16 replaces.
- If OCR fails on any page, the upload fails, names the page and stores nothing.

## Edge cases and failure states to test

- [ ] A PDF with digital, scanned and digital pages gives text in page order, and every chunk's span matches the stored text.
- [ ] A clause that crosses from a digital page to a scanned one is found once.
- [ ] A key number quoted from an OCR page is `needs_review`; the same number from a digital page is `ok`.
- [ ] An injection that appears only in a scanned page is quarantined.
- [ ] OCR service down, or empty output for a page with content: clear error, nothing stored.
- [ ] A fully digital PDF makes no OCR call.
- [ ] By hand: run the real scanned fixture through the real model and record the output in the PR.

## Dependencies

**Blocked by:**

- [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files
- [W1-10](W1-10-pdf-docx.md) Ingest digital PDF and DOCX files

**Blocks:**

- [W1-16](W1-16-ocr-second-reader.md) Re-read key OCR numbers with a second engine
- [W2-22](W2-22-delete-document.md) Delete a user's document and everything made from it

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
