import pytest
from pydantic import ValidationError

from tarot.schemas import Document, Page, PageEngine, Span

HASH = "a" * 64


def page(number, engine=PageEngine.pdfium, start=None, end=None, image=None):
    span = Span(start=start, end=end) if start is not None else None
    return Page(number=number, engine=engine, span=span, image=image)


def scanned(number, start, end):
    return page(number, PageEngine.paddleocr_vl, start, end, f"{HASH}-page-{number}.png")


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"number": 1, "engine": "paddleocr_vl", "span": {"start": 0, "end": 1}}, "page image"),
        ({"number": 1, "engine": "pdfium", "image": f"{HASH}-page-1.png"}, "page image"),
        ({"number": 1, "engine": "paddleocr_vl", "image": f"{HASH}-page-1.png"}, "have text"),
        ({"number": 0, "engine": "pdfium"}, "greater than or equal to 1"),
        ({"number": 1, "engine": "pdfium", "image": "../page-1.png"}, "pattern"),
        ({"number": 1, "engine": "tesseract"}, "Input should be"),
    ],
)
def test_page_rejects(fields, message):
    with pytest.raises(ValidationError, match=message):
        Page.model_validate(fields)


def document(pages, file_type="pdf"):
    return Document(
        document_id="d", source="upload", file_type=file_type, content_hash=HASH, pages=pages
    )


@pytest.mark.parametrize(
    ("pages", "file_type", "message"),
    [
        ((page(2),), "pdf", "numbered 1, 2, 3"),
        ((page(1), page(1)), "pdf", "numbered 1, 2, 3"),
        ((page(1, start=5, end=9), page(2, start=0, end=4)), "pdf", "in page order"),
        ((page(1, start=0, end=5), page(2, start=4, end=9)), "pdf", "must not overlap"),
        ((page(1),), "docx", "only a PDF has pages"),
    ],
)
def test_document_pages_reject(pages, file_type, message):
    with pytest.raises(ValidationError, match=message):
        document(pages, file_type)


def test_document_pages_accept_touching_spans_and_blank_pages():
    pages = (page(1, start=0, end=4), page(2), scanned(3, 4, 9))
    assert document(pages).pages == pages
