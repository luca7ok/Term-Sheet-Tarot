import importlib.util
import json
from pathlib import Path

import pytest

from tarot.ingest import parse

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def recorded_pdf_pages():
    recorded = {
        (FIXTURES / name).read_bytes(): [tuple(page) for page in pages]
        for name, pages in json.loads((FIXTURES / "pdf_pages.json").read_text()).items()
    }
    if importlib.util.find_spec("pypdfium2") is not None:
        assert {raw: parse._pdf_pages(raw) for raw in recorded} == recorded
    return recorded


@pytest.fixture
def pdf_reader(monkeypatch, recorded_pdf_pages):
    if importlib.util.find_spec("pypdfium2") is None:
        monkeypatch.setattr(parse, "_pdf_pages", recorded_pdf_pages.__getitem__)
        monkeypatch.setattr(
            parse,
            "_render_pages",
            lambda raw, numbers: {
                n: parse.PageImage(b"\x89PNG\r\n\x1a\n page %d" % n, has_ink=True) for n in numbers
            },
        )
