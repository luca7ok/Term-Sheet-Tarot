import ctypes
import importlib
import io
import itertools
import json
import math
import re
import sqlite3
import zipfile
import zlib
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal, NamedTuple, Self
from xml.etree import ElementTree

from pydantic import Field, model_validator

from tarot.ingest.ocr import OcrReader, OcrServiceError
from tarot.ontology.clauses import HEADINGS
from tarot.schemas import (
    Document,
    DocumentSource,
    EdgarMetadata,
    FileType,
    Page,
    PageEngine,
    Span,
    TarotModel,
    sha256_hex,
)

DB_PATH = Path("data/tarot.db")
PARSER_VERSION = "stdlib-regex-3"  # bump when parsing output changes, forces a re-parse
PDF_PARSER_VERSION = "pdfium-2"
DOCX_PARSER_VERSION = "docling-1"
FILE_TYPES = {
    ".htm": FileType.HTML,
    ".html": FileType.HTML,
    ".pdf": FileType.PDF,
    ".docx": FileType.DOCX,
}
SCAN_FOOTER_MAX_CHARS = 300
DOCX_MAX_BYTES = 100_000_000
WORD_XML_MAX_BYTES = 20_000_000
SCAN_MIN_IMAGE_SHARE = 0.5
OCR_DPI = 200
OCR_MAX_PIXELS = 25_000_000
OCR_MAX_PAGES = 100
BLANK_BLOCK_PIXELS = 8
BLANK_MAX_CONTRAST = 12
PAGE_IMAGE_FOLDER = "pages"
PDF_POINTS_PER_INCH = 72
FOOTNOTE_MIN_RISE = 0.1
NEXT_LINE_MIN_RISE = 1.0
SUPERSCRIPT_HEIGHT = 1000
BLOCK_TAGS = {
    "p",
    "div",
    "br",
    "tr",
    "li",
    "table",
    "center",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
}
CELL_TAGS = {"td", "th"}
# Article lines carry only a number (title may follow on the next line); sections need a
# capitalised title and a full stop so "pursuant to Section 4.2 hereof" does not match.
HEADING_RE = re.compile(
    r"^[ \t]*(?:(?P<art>(?:ARTICLE|Article)[ \t]+(?:[IVXLC]+|\d+)\b[.:]?"
    r"(?:[ \t]+[A-Z][^\n]{0,80})?)[ \t]*$"
    r"|(?P<sec>(?:(?:SECTION|Section)[ \t]+)?(?P<num>\d+(?:\.\d+)*)\.?[ \t]+[A-Z][^.\n]{0,80}\.))",
    re.M,
)
_TITLES = "|".join(re.escape(title) for titles in HEADINGS.values() for title in titles)
KNOWN_TITLE_LINE_RE = re.compile(
    rf"^[ \t]*(?P<span>(?P<title>(?:{_TITLES})\.?)(?:[ \t]*:)?)[ \t]*$", re.M | re.I
)
SENTENCE_RUNS_ON_RE = re.compile(
    r"(?:,|\b(?:the|a|an|of|by|to|or|and|any|each|such|its|for|in|on|under|upon|from|with))$"
)
_NUMBER = r"(?:(?:SECTION|Section)[ \t]+)?\d+(?:\.\d+)*\.?"
CLAUSE_MARKER_RE = re.compile(_NUMBER + r"|(?:ARTICLE|Article)[ \t]+(?:[IVXLC]+|\d+)[.:]?")
_UNAMBIGUOUS_CLAUSE = (
    r"(?:(?:SECTION|Section)[ \t]+\d+(?:\.\d+)*\.?|\d+(?:(?:\.\d+)+\.?|\.))[ \t]+[A-Z]"
)
_REST_OF_TITLE = (
    r"(?:[A-Za-z][\w-]*\."
    r"|(?:(?:[A-Z][\w'’-]*|and|or|of|to|the|for|in|on|with)[ ,]+)*[A-Z][\w'’-]*\.)"
)
SPLIT_HEADING_RE = re.compile(rf"^({_UNAMBIGUOUS_CLAUSE}[^.\n]*)\n(?={_REST_OF_TITLE})", re.M)
# PDFium's mark for a line that ends in a hyphen.
HYPHEN_BEFORE_CLAUSE_RE = re.compile(rf"\x02(?={_UNAMBIGUOUS_CLAUSE})")
# Docling drops moved text and writes the equation 5 as "$5$". The second namespace is "strict".
MOVED_TAGS = {
    f"{{{namespace}}}{name}"
    for namespace in (
        "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
        "http://purl.oclc.org/ooxml/wordprocessingml/main",
    )
    for name in ("moveTo", "moveFrom")
}
EQUATION_TAGS = {
    "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath",
    "{http://purl.oclc.org/ooxml/officeDocument/math}oMath",
}
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class DocumentRejected(ValueError):
    """The upload cannot be read. The message is written for the user."""


class Heading(TarotModel):
    level: int
    title: str
    span: Span


class ParsedDocument(TarotModel):
    document: Document
    text: str
    headings: tuple[Heading, ...] = ()
    page_images: dict[int, bytes] = Field(default_factory=dict, exclude=True, repr=False)

    @model_validator(mode="after")
    def _headings_inside_text(self) -> Self:
        for h in self.headings:
            if h.span.end > len(self.text) or h.title not in self.text[h.span.start : h.span.end]:
                raise ValueError(f"heading {h.title!r} not found at its span")
        return self


class _Stripper(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.after_cell = False

    def handle_starttag(self, tag, attrs):
        self.after_cell = False
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in CELL_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        self.after_cell = tag in CELL_TAGS
        if tag in ("script", "style"):
            self.skip -= 1
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in CELL_TAGS:
            self.parts.append(" ")

    def handle_data(self, data):
        if self.after_cell and not data.strip():
            return  # Formatting between cells must not split a row.
        self.after_cell = False
        if not self.skip:
            self.parts.append(data)


def _normalize(text: str) -> str:
    lines = (re.sub(r"[ \t\xa0\r\f\v]+", " ", line).strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def find_headings(text: str) -> tuple[Heading, ...]:
    out = []
    for m in HEADING_RE.finditer(text):
        title = m.group(0).strip()
        level = 1 if m["art"] else 2 if m["num"].count(".") < 2 else 3
        start = m.start() + len(m.group(0)) - len(m.group(0).lstrip())
        out.append(Heading(level=level, title=title, span=Span(start=start, end=m.end())))
    if out:
        return tuple(out)
    for m in KNOWN_TITLE_LINE_RE.finditer(text):
        above = text[: m.start()].removesuffix("\n").rpartition("\n")[2].rstrip()
        if SENTENCE_RUNS_ON_RE.search(above):
            continue
        span = Span(start=m.start("span"), end=m.end("span"))
        out.append(Heading(level=2, title=m["title"], span=span))
    return tuple(out)


def _file_type(path: Path) -> FileType:
    return FILE_TYPES.get(Path(path).suffix.lower(), FileType.TXT)


def _shift_symbols(text: str) -> str:
    # Word can store a Symbol font character shifted by F000, and Docling shifts it back.
    return re.sub(r"[\uf020-\uf07e]", lambda match: chr(ord(match[0]) - 0xF000), text)


def _check_runs(root: ElementTree.Element, styles: ElementTree.Element | None) -> None:
    word = root.tag.partition("}")[0] + "}"
    val = f"{word}val"
    if styles is None:
        styles = ElementTree.Element("styles")
    by_id = {style.get(f"{word}styleId"): style for style in styles.iter(f"{word}style")}
    default = next(
        (
            style_id
            for style_id, style in by_id.items()
            if style.get(f"{word}type") == "paragraph"
            and style.get(f"{word}default") in ("1", "true", "on")
        ),
        None,
    )

    def formatting(body_style: str | None, run: ElementTree.Element, name: str) -> str:
        path = f"{word}rPr/{word}{name}"
        found = run.find(path)
        character = run.find(f"{word}rPr/{word}rStyle")
        for style_id in (
            None if character is None else character.get(val),
            body_style,
        ):
            seen = set()
            while found is None and style_id in by_id and style_id not in seen:
                seen.add(style_id)
                found = by_id[style_id].find(path)
                parent = by_id[style_id].find(f"{word}basedOn")
                style_id = None if parent is None else parent.get(val)
        if found is None:
            found = styles.find(f"{word}docDefaults/{word}rPrDefault/{path}")
        return "off" if found is None else found.get(val, "on")

    def runs(node: ElementTree.Element) -> Iterator[ElementTree.Element]:
        for child in node:
            if child.tag == f"{word}r":
                yield child
            elif child.tag not in (f"{word}p", f"{word}del"):
                yield from runs(child)

    separators = {f"{word}{name}": " " for name in ("tab", "ptab", "cr")}
    separators[f"{word}noBreakHyphen"] = "-"

    def text_of(part: ElementTree.Element) -> str:
        if part.tag == f"{word}t":
            return _shift_symbols(part.text or "")
        if part.tag == f"{word}sym":
            try:
                return _shift_symbols(chr(int(part.get(f"{word}char", ""), 16)))
            except (ValueError, OverflowError):
                return ""
        # Docling keeps a tab and a line break, and drops a page break
        line_break = part.tag == f"{word}br" and part.get(f"{word}type") in (None, "textWrapping")
        return " " if line_break else separators.get(part.tag, "")

    for paragraph in root.iter(f"{word}p"):
        before, height = "", 0
        body = paragraph.find(f"{word}pPr/{word}pStyle")
        body_style = default if body is None else body.get(val)
        for run in runs(paragraph):
            text = "".join(text_of(part) for part in run)
            if text.strip() and any(
                formatting(body_style, run, name) not in ("off", "0", "false")
                for name in ("strike", "dstrike")
            ):
                raise DocumentRejected("contains struck-out text: delete it and upload again")
            position = re.match(r"-?[0-9]+", formatting(body_style, run, "position"))
            run_height = int(position[0]) if position else 0
            if formatting(body_style, run, "vertAlign") == "superscript":
                run_height += SUPERSCRIPT_HEIGHT
            if (
                run_height > max(height, 0)
                and re.search(r"[0-9][.,]?$", before)
                and re.match(r"[.,]?[0-9]", text)
            ):
                raise DocumentRejected(
                    "has a raised digit right after a number, such as a footnote mark:"
                    " put a space before it and upload again"
                )
            only_punctuation = not text.strip(".,")
            if not only_punctuation:
                height = run_height
            before = (before + text)[-2:]


def _read_word_xml(archive: zipfile.ZipFile, name: str) -> ElementTree.Element:
    with archive.open(name) as member:
        xml = member.read(WORD_XML_MAX_BYTES + 1)
    if len(xml) > WORD_XML_MAX_BYTES:
        raise DocumentRejected("is too large when unpacked")
    return ElementTree.fromstring(xml)


def _check_file(raw: bytes, file_type: FileType) -> None:
    if not raw:
        raise DocumentRejected("is empty")
    if file_type is FileType.PDF:
        if b"%PDF-" not in raw[:1024]:  # readers allow a few bytes before the signature
            raise DocumentRejected("is not a PDF file")
        return
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if sum(member.file_size for member in archive.infolist()) > DOCX_MAX_BYTES:
                raise DocumentRejected("is too large when unpacked")
            root = _read_word_xml(archive, "word/document.xml")
            has_styles = "word/styles.xml" in archive.namelist()
            styles = _read_word_xml(archive, "word/styles.xml") if has_styles else None
    except DocumentRejected:
        raise
    except (
        zipfile.BadZipFile,
        zlib.error,
        ElementTree.ParseError,
        LookupError,
        RuntimeError,  # an encrypted or unsupported archive
        ValueError,  # an unsupported text encoding
    ) as error:
        raise DocumentRejected("is not a readable Word file") from error
    tags = {element.tag for element in root.iter()}
    if tags & MOVED_TAGS:
        raise DocumentRejected(
            "contains moved text in tracked changes: accept all changes in Word and upload again"
        )
    if tags & EQUATION_TAGS:
        raise DocumentRejected("contains an equation: type it as plain text and upload again")
    _check_runs(root, styles)


def _import_extra(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ImportError as error:
        raise DocumentRejected(
            "cannot be read on this server: install the 'documents' extra"
            " (uv sync --extra documents)"
        ) from error


def list_marker(marker: str) -> str:
    return marker if CLAUSE_MARKER_RE.fullmatch(marker) else f"- {marker}".strip()


def _docling_convert(raw: bytes) -> tuple[str, str]:
    models = _import_extra("docling.datamodel.base_models")
    converter = _import_extra("docling.document_converter")
    types = _import_extra("docling_core.types.doc")
    base = _import_extra("docling_core.transforms.serializer.base")
    common = _import_extra("docling_core.transforms.serializer.common")
    markdown = _import_extra("docling_core.transforms.serializer.markdown")
    plain = _import_extra("docling_core.transforms.serializer.plain_text")

    def serialize_rows(self, *, item, doc_serializer, doc, **kwargs):
        rows = []
        for i, row in enumerate(item.data.grid):
            cells = []
            for j, cell in enumerate(row):
                if (cell.start_row_offset_idx, cell.start_col_offset_idx) != (i, j):
                    continue  # the grid repeats a merged cell
                text = cell.text
                if isinstance(cell, types.RichTableCell):
                    inner = cell.ref.resolve(doc=doc)
                    text = doc_serializer.serialize(item=inner, **kwargs).text
                cells.append(" ".join(text.split()))
            rows.append(" ".join(cells))
        return common.create_ser_result(text="\n".join(rows), span_source=item)

    row_serializer = type(
        "RowSerializer", (base.BaseTableSerializer,), {"serialize": serialize_rows}
    )
    stream = models.DocumentStream(name="upload.docx", stream=io.BytesIO(raw))
    result = converter.DocumentConverter(allowed_formats=[models.InputFormat.DOCX]).convert(
        stream, raises_on_error=False
    )
    for item in result.document.texts:
        if isinstance(item, types.ListItem):
            item.marker = list_marker(item.marker)
    params = plain.PlainTextParams(
        ensure_valid_list_item_marker=False,
        orig_list_item_marker_mode=markdown.OrigListItemMarkerMode.ALWAYS,
    )
    serializer = plain.PlainTextDocSerializer(
        doc=result.document, params=params, table_serializer=row_serializer()
    )
    return result.status.value, serializer.serialize().text


def has_raised_digit(text: str, measure: Callable[[int], tuple[float, float]]) -> bool:
    for match in re.finditer(r"[0-9](?=[.,]?([0-9]))", text):
        baseline, size = measure(match.start())
        next_baseline, _ = measure(match.start(1))
        rise = next_baseline - baseline
        if FOOTNOTE_MIN_RISE * size < rise < NEXT_LINE_MIN_RISE * size:
            return True
    return False


def _page_has_raised_digit(textpage: Any, api: Any) -> bool:
    def measure(index: int) -> tuple[float, float]:
        matrix, x, y = api.FS_MATRIX(), ctypes.c_double(), ctypes.c_double()
        api.FPDFText_GetMatrix(textpage, index, matrix)
        api.FPDFText_GetCharOrigin(textpage, index, x, y)
        # The matrix can scale, rotate, slant or flip the text, so measure across its line.
        length = math.hypot(matrix.a, matrix.b) or 1
        across_x, across_y = -matrix.b / length, matrix.a / length
        size = api.FPDFText_GetFontSize(textpage, index)
        size *= across_x * matrix.c + across_y * matrix.d
        up = math.copysign(1, size)
        return up * (x.value * across_x + y.value * across_y), abs(size)

    count = textpage.count_chars()
    text = "".join(chr(api.FPDFText_GetUnicode(textpage, i)) for i in range(count))
    return has_raised_digit(text, measure)


def page_kind(chars: int, objects: int, image_share: float) -> Literal["text", "blank", "scanned"]:
    if chars == 0:
        return "scanned" if objects else "blank"
    if chars < SCAN_FOOTER_MAX_CHARS and image_share >= SCAN_MIN_IMAGE_SHARE:
        return "scanned"
    return "text"


def _image_box(
    image: Any, page_box: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    box = image.get_bounds()
    form = image.container
    while form:  # a nested image is placed in the coordinates of the form around it
        box = form.get_matrix().on_rect(*box)
        form = form.container
    return (
        max(box[0], page_box[0]),
        max(box[1], page_box[1]),
        min(box[2], page_box[2]),
        min(box[3], page_box[3]),
    )


def _covered_area(boxes: list[tuple[float, float, float, float]]) -> float:
    area = 0.0
    edges = sorted({edge for left, _, right, _ in boxes for edge in (left, right)})
    for left, right in itertools.pairwise(edges):
        covered_to = -math.inf
        for bottom, top in sorted((b[1], b[3]) for b in boxes if b[0] <= left and right <= b[2]):
            area += (right - left) * max(top - max(bottom, covered_to), 0)
            covered_to = max(covered_to, top)
    return area


def _pdf_pages(raw: bytes) -> list[tuple[str, str]]:
    pdfium = _import_extra("pypdfium2")
    pages: list[tuple[str, str]] = []
    try:
        with pdfium.PdfDocument(raw) as pdf:
            for number, page in enumerate(pdf, 1):
                textpage = page.get_textpage()
                text = textpage.get_text_bounded()
                if _page_has_raised_digit(textpage, pdfium.raw):
                    raise DocumentRejected(
                        f"page {number} has a raised digit right after a number, such as a footnote"
                        " mark: upload the Word version with a space before the mark"
                    )
                chars = len("".join(text.split()))
                # a font without a character map gives control characters, not text
                if CONTROL_RE.search(re.sub(r"[\r\x02]", "", text)):
                    chars = 0
                objects = list(page.get_objects())
                left, bottom, right, top = box = page.get_bbox()
                images = [o for o in objects if o.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE]
                area = _covered_area([_image_box(image, box) for image in images])
                page_area = (right - left) * (top - bottom)
                share = area / page_area if page_area else 0
                pages.append((page_kind(chars, len(objects), share), text))
    except pdfium.PdfiumError as error:
        if error.err_code == pdfium.raw.FPDF_ERR_PASSWORD:
            raise DocumentRejected("needs a password") from error
        raise DocumentRejected("is damaged and cannot be read") from error
    return pages


class PageImage(NamedTuple):
    png: bytes
    has_ink: bool


def _has_ink(pixels: Any) -> bool:
    size = BLANK_BLOCK_PIXELS
    rows, columns = (length // size * size for length in pixels.shape[:2])
    if not rows or not columns:
        return True
    blocks = pixels[:rows, :columns].reshape(rows // size, size, columns // size, size)
    shades = blocks.mean(axis=(1, 3))
    return bool(shades.max() - shades.min() > BLANK_MAX_CONTRAST)


def _render_pages(raw: bytes, numbers: list[int]) -> dict[int, PageImage]:
    pdfium = _import_extra("pypdfium2")
    images: dict[int, PageImage] = {}
    with pdfium.PdfDocument(raw) as pdf:
        for number in numbers:
            try:
                page = pdf[number - 1]
                width, height = page.get_size()
                scale = min(
                    OCR_DPI / PDF_POINTS_PER_INCH, math.sqrt(OCR_MAX_PIXELS / (width * height))
                )
                bitmap = page.render(scale=scale, grayscale=True)
                png = io.BytesIO()
                bitmap.to_pil().save(png, format="PNG")
                has_ink = _has_ink(bitmap.to_numpy().squeeze())
            except (RuntimeError, ArithmeticError, MemoryError, OSError, ValueError) as error:
                raise DocumentRejected(
                    f"page {number} could not be turned into an image"
                ) from error
            images[number] = PageImage(png.getvalue(), has_ink)
    return images


def _read_by_ocr(ocr: OcrReader, number: int, image: PageImage) -> str | None:
    try:
        text = ocr(image.png)
    except OcrServiceError as error:
        raise DocumentRejected(f"page {number} could not be read: {error}") from error
    if not any(map(_visible, text)):
        if not image.has_ink:
            return None
        raise DocumentRejected(f"page {number} is scanned, but OCR found no text on it")
    return text


ReadPages = list[tuple[PageEngine, str]]


def _pdf_text(raw: bytes, ocr: OcrReader | None) -> tuple[str, ReadPages, dict[int, bytes]]:
    pages = _pdf_pages(raw)
    scanned = [n for n, (kind, _) in enumerate(pages, 1) if kind == "scanned"]
    read: ReadPages = [(PageEngine.pdfium, page) for _, page in pages]
    images: dict[int, bytes] = {}
    if scanned:
        if ocr is None:
            noun, verb = ("page", "is") if len(scanned) == 1 else ("pages", "are")
            raise DocumentRejected(
                f"{noun} {', '.join(map(str, scanned))} {verb} scanned and {verb} not supported yet"
            )
        if len(scanned) > OCR_MAX_PAGES:
            raise DocumentRejected(
                f"has {len(scanned)} scanned pages, and at most {OCR_MAX_PAGES} can be read"
            )
        for number, image in _render_pages(raw, scanned).items():
            page_text = _read_by_ocr(ocr, number, image)
            if page_text is not None:
                read[number - 1] = (PageEngine.paddleocr_vl, page_text)
                images[number] = image.png
    text = "\n".join(page for _, page in read).replace("\r\n", "\n")
    text = HYPHEN_BEFORE_CLAUSE_RE.sub("-\n", text).replace("\x02", "-")
    return SPLIT_HEADING_RE.sub(r"\1 ", _normalize(CONTROL_RE.sub(" ", text))), read, images


def _docx_text(raw: bytes) -> str:
    status, text = _docling_convert(raw)
    if status != "success":
        raise DocumentRejected("could not be read completely")
    return text


def _document_text(
    raw: bytes, file_type: FileType, ocr: OcrReader | None
) -> tuple[str, ReadPages, dict[int, bytes]]:
    _check_file(raw, file_type)
    if file_type is FileType.PDF:
        text, read, images = _pdf_text(raw, ocr)
    else:
        text, read, images = _docx_text(raw), [], {}
    if not text.strip():
        raise DocumentRejected("contains no text")
    return text, read, images


def _visible(char: str) -> bool:
    return char == "\x02" or not (char.isspace() or CONTROL_RE.match(char))


def page_spans(page_texts: Sequence[str], text: str) -> list[Span | None]:
    if not page_texts:
        return []
    counts = [sum(map(_visible, page)) for page in page_texts]
    positions = [i for i, char in enumerate(text) if not char.isspace()]
    if len(positions) != sum(counts):
        raise ValueError("the merged text does not hold exactly the characters of its pages")
    spans: list[Span | None] = []
    first = 0
    for count in counts:
        last = first + count - 1
        spans.append(Span(start=positions[first], end=positions[last] + 1) if count else None)
        first += count
    return spans


def page_image_name(content_hash: str, number: int) -> str:
    return f"{content_hash}-page-{number}.png"


def _reject_blank_upload(source: DocumentSource, raw: bytes, text: str) -> None:
    # filings are left alone: one blank filing must not stop a corpus run. So is a 0-byte .txt,
    # which the ingest tool accepts and the API refuses before it gets here
    if source is DocumentSource.UPLOAD and raw and not text.strip():
        raise DocumentRejected("contains no text")


def parse_file(
    path: Path,
    document_id: str,
    source: DocumentSource,
    edgar: EdgarMetadata | None = None,
    *,
    kind: str | None = None,
    ocr: OcrReader | None = None,
) -> ParsedDocument:
    raw = Path(path).read_bytes()
    file_type = _file_type(path)
    read: ReadPages = []
    images: dict[int, bytes] = {}
    if file_type in (FileType.PDF, FileType.DOCX):
        text, read, images = _document_text(raw, file_type, ocr)
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:  # pre-2010 EDGAR filings are often Windows-1252
            text = raw.decode("cp1252", errors="replace")
    if file_type is FileType.HTML:
        stripper = _Stripper()
        stripper.feed(text)
        text = unescape("".join(stripper.parts))
    text = _normalize(text)
    _reject_blank_upload(source, raw, text)
    content_hash = sha256_hex(raw)
    spans = page_spans([page for _, page in read], text)
    pages = tuple(
        Page(
            number=number,
            engine=engine,
            span=span,
            image=page_image_name(content_hash, number) if number in images else None,
        )
        for number, ((engine, _), span) in enumerate(zip(read, spans, strict=True), 1)
    )
    doc = Document(
        document_id=document_id,
        source=source,
        file_type=file_type,
        content_hash=content_hash,
        edgar=edgar,
        kind=kind,
        pages=pages,
    )
    return ParsedDocument(document=doc, text=text, headings=find_headings(text), page_images=images)


def _parser_version(file_type: str) -> str:
    if file_type == FileType.PDF:
        return PDF_PARSER_VERSION
    return DOCX_PARSER_VERSION if file_type == FileType.DOCX else PARSER_VERSION


class Store:
    def __init__(self, path: Path = DB_PATH):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA secure_delete = ON").fetchone()
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS documents (document_id TEXT PRIMARY KEY, content_hash TEXT,"
            " parser_version TEXT, document_json TEXT, text TEXT, headings_json TEXT)"
        )

    @contextmanager
    def writing(self) -> Iterator[sqlite3.Connection]:
        if self.db.in_transaction:
            yield self.db
            return
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield self.db

    def get(self, document_id: str) -> ParsedDocument | None:
        row = self.db.execute(
            "SELECT document_json, text, headings_json, parser_version,"
            " json_extract(document_json, '$.file_type') FROM documents WHERE document_id = ?",
            (document_id,),
        ).fetchone()
        if row is None or row[3] != _parser_version(row[4]):
            return None
        return ParsedDocument(
            document=Document.model_validate_json(row[0]),
            text=row[1],
            headings=tuple(Heading.model_validate(h) for h in json.loads(row[2])),
        )

    def has_content(self, document_id: str, content_hash: str) -> bool:
        return (
            self.db.execute(
                "SELECT 1 FROM documents WHERE document_id = ? AND content_hash = ?",
                (document_id, content_hash),
            ).fetchone()
            is not None
        )

    def put(self, parsed: ParsedDocument) -> None:
        with self.writing() as db:
            db.execute(
                "INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?, ?, ?)",
                (
                    parsed.document.document_id,
                    parsed.document.content_hash,
                    _parser_version(parsed.document.file_type),
                    parsed.document.model_dump_json(),
                    parsed.text,
                    json.dumps([h.model_dump() for h in parsed.headings]),
                ),
            )


def load_or_parse(
    store: Store,
    path: Path,
    document_id: str,
    source: DocumentSource,
    edgar: EdgarMetadata | None = None,
    *,
    kind: str | None = None,
    ocr: OcrReader | None = None,
) -> tuple[ParsedDocument, bool]:
    cached = store.get(document_id)
    if cached and cached.document.kind == kind and cached.document.file_type == _file_type(path):
        raw = Path(path).read_bytes()
        if cached.document.content_hash == sha256_hex(raw):
            _reject_blank_upload(source, raw, cached.text)
            return cached, True
    return parse_file(path, document_id, source, edgar, kind=kind, ocr=ocr), False


def parse_and_store(
    store: Store,
    path: Path,
    document_id: str,
    source: DocumentSource,
    edgar: EdgarMetadata | None = None,
    *,
    kind: str | None = None,
) -> tuple[ParsedDocument, bool]:
    """Returns (parsed, skipped)."""
    parsed, cached = load_or_parse(store, path, document_id, source, edgar, kind=kind)
    if not cached:
        store.put(parsed)
    return parsed, cached
