# W1-10: Ingest digital PDF and DOCX files

**Status:** ready-for-agent

**What to build:** A user can upload a term sheet as a PDF or DOCX and search it like an HTML filing.

## Files

- Modify `src/tarot/ingest/parse.py`
- Modify `src/tarot/mcp_server/server.py`: `SUFFIXES`
- Create `tests/test_parse_documents.py`; add small fixtures in `tests/fixtures/`

## Read

From `docs/arhitecture.md`, read only: §1.4, diagram only.

## Rules

- PDFium reads the text of digital PDF pages and Docling reads DOCX. Docling merged short numbered PDF lines into one paragraph and lost their headings.
- The text from both goes through the existing `_normalize` and `find_headings`, so spans index the stored text as they do for HTML.
- HTML and TXT parsing must not change: G1 offsets depend on it. Do not bump `PARSER_VERSION` for those types.
- Decide page by page whether a PDF page has a usable text layer, in one function that W1-15 reuses. A blank page is not a scanned page.
- Until W1-15 merges, reject a PDF that has any scanned page, and name the pages: "pages 3, 4 are scanned and are not supported yet". OCR is in W1-15.
- PDF and DOCX get their own parser version.
- Docling and pypdfium2 come from the `documents` extra added in W0-01. Import them only when a PDF or DOCX arrives. If one is not installed, the error says which extra to install.
- CI does not install that extra, so tests inject fake readers. Run the real fixtures by hand and record the result in the PR.

## Edge cases and failure states to test

- [ ] The same term sheet as PDF, DOCX and TXT gives the same headings, and every chunk's span matches the stored text.
- [ ] Rejected with a clear message and nothing stored: a scanned PDF, an encrypted PDF, a corrupt DOCX, a zero-byte file, a `.pdf` that is not a PDF.
- [ ] All existing parser tests pass unchanged, including the G1 offset test in `tests/test_retrieval_evaluate.py`.
- [ ] `tests/test_mcp_server.py` uses a fake `x.pdf` as a bad path. It must still be rejected.
- [ ] A PDF with one scanned page among digital pages is rejected and names that page.
- [ ] A digital PDF with one blank page is accepted.
- [ ] The fixture has at least three headings, so the headings test cannot pass on empty lists.

## Dependencies

**Blocked by:**

- [W0-01](W0-01-toolchain.md) Add mypy to the gates and add the project dependencies
- [W1-09](W1-09-injection-screen.md) Screen uploads with Shieldstral and quarantine flagged files

**Blocks:**

- [W1-15](W1-15-ocr-pages.md) Read scanned pages with OCR
- [W2-24](W2-24-first-web-page.md) Show an upload and its risk table on a web page

## Done when

- [ ] Every test above exists and passes: `pytest`
- [ ] `ruff check .` and `ruff format --check .` pass
- [ ] `mypy src/` passes
- [ ] No `# noqa`, `# type: ignore` or skipped test was added, and no existing assertion was weakened
- [ ] `bash scripts/verify.sh` prints `==> ALL GATES GREEN`
