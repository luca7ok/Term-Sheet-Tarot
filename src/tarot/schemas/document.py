import itertools
from datetime import date
from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from tarot.schemas.base import TarotModel
from tarot.schemas.span import Span


class DocumentSource(StrEnum):
    EDGAR = "edgar"
    NVCA = "nvca"
    SERIES_SEED = "series_seed"
    YC_SAFE = "yc_safe"
    SYNTHETIC = "synthetic"
    UPLOAD = "upload"


class FileType(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    HTML = "html"
    TXT = "txt"


class EdgarMetadata(TarotModel):
    cik: str = Field(pattern=r"^\d{10}$")
    accession_number: str = Field(pattern=r"^\d{10}-\d{2}-\d{6}$")
    company_name: str
    form_type: str
    filing_date: date
    exhibit: str


class PageEngine(StrEnum):
    pdfium = "pdfium"
    paddleocr_vl = "paddleocr_vl"


class Page(TarotModel):
    number: int = Field(ge=1, strict=True)
    engine: PageEngine
    span: Span | None = Field(
        default=None, description="Where the page's text is in the stored text; None if it has none"
    )
    image: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}-page-[1-9][0-9]*\.png$",
        description="File name of the page image in the pages folder of the upload directory",
    )

    @model_validator(mode="after")
    def _ocr_pages_have_text_and_an_image(self) -> Self:
        read_by_ocr = self.engine is PageEngine.paddleocr_vl
        if read_by_ocr != (self.image is not None):
            raise ValueError("a page image is required for OCR pages and only for them")
        if read_by_ocr and self.span is None:
            raise ValueError("an OCR page must have text")
        return self


class Document(TarotModel):
    document_id: str
    source: DocumentSource
    file_type: FileType
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    title: str | None = None
    kind: str | None = None
    edgar: EdgarMetadata | None = None
    pages: tuple[Page, ...] = ()

    @model_validator(mode="after")
    def _edgar_metadata_matches_source(self) -> Self:
        if (self.source == DocumentSource.EDGAR) != (self.edgar is not None):
            raise ValueError("edgar metadata is required for EDGAR documents and only for them")
        return self

    @model_validator(mode="after")
    def _pages_in_order(self) -> Self:
        if self.pages and self.file_type is not FileType.PDF:
            raise ValueError("only a PDF has pages")
        if [page.number for page in self.pages] != list(range(1, len(self.pages) + 1)):
            raise ValueError("pages must be numbered 1, 2, 3 and so on, in order")
        spans = [page.span for page in self.pages if page.span is not None]
        if any(before.end > after.start for before, after in itertools.pairwise(spans)):
            raise ValueError("page spans must be in page order and must not overlap")
        return self
