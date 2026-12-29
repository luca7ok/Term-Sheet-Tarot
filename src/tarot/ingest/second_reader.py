import importlib
import re
from collections.abc import Callable, Sequence
from difflib import SequenceMatcher
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

from tarot.ingest.ocr import OcrReader, ocr_key_numbers, overlaps
from tarot.schemas import Page, Span, Status
from tarot.schemas.extraction import Evidence, ExtractedClause
from tarot.schemas.ocr import Comparison, OcrReading
from tarot.slice.extract import _REFERENCE, _blank, _number_groups
from tarot.slice.verify import _SERIES, _normalize

CONTEXT_CHARS = 30
MIN_CONTEXT_CHARS = 15
MIN_SIMILARITY = 0.8

_SPLIT_NUMBER_RE = re.compile(r"[\s.,]{1,3}")


class SecondReaderError(RuntimeError):
    pass


class PageReading(NamedTuple):
    text: str = ""
    error: str | None = None


class _PageNumber(NamedTuple):
    start: int
    stop: int
    written: str
    value: Fraction | None
    before: str
    after: str


@cache
def _engine() -> Any:
    try:
        rapidocr = importlib.import_module("rapidocr")
    except ImportError as error:
        raise SecondReaderError(
            "install the 'documents' extra (uv sync --extra documents)"
        ) from error
    torch = rapidocr.EngineType.TORCH
    return rapidocr.RapidOCR(
        params={
            "Global.log_level": "warning",
            "EngineConfig.torch.use_cuda": False,
            "Det.engine_type": torch,
            "Cls.engine_type": torch,
            "Rec.engine_type": torch,
        }
    )


def read_page_again(png: bytes) -> str:
    engine = _engine()
    try:
        output = engine(png)
    except Exception as error:
        raise SecondReaderError(f"RapidOCR failed: {error}") from error
    return "\n".join(output.txts or ())


def stored_page_reader(folder: Path, read: OcrReader) -> Callable[[str], PageReading]:
    @cache
    def read_once(image: str) -> PageReading:
        try:
            return PageReading(text=read((folder / image).read_bytes()))
        except OSError as error:
            return PageReading(error=f"the page image could not be opened: {error.strerror}")
        except SecondReaderError as error:
            return PageReading(error=f"the second reader is not available: {error}")

    return read_once


def _letters(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


def _page_numbers(text: str) -> list[_PageNumber]:
    """Expects normalized text."""
    groups = list(_number_groups(_blank(_REFERENCE, _blank(_SERIES, text))))
    numbers = []
    for i, (start, stop, value) in enumerate(groups):
        glued = text[start - 1 : start].isalnum() or text[stop : stop + 1].isalnum()
        neighbours = [text[groups[i - 1][1] : start]] if i else []
        neighbours += [text[stop : groups[i + 1][0]]] if i + 1 < len(groups) else []
        if glued or any(_SPLIT_NUMBER_RE.fullmatch(gap) for gap in neighbours):
            value = None
        numbers.append(
            _PageNumber(
                start,
                stop,
                text[start:stop],
                value,
                _letters(text[:start])[-CONTEXT_CHARS:],
                _letters(text[stop:])[:CONTEXT_CHARS],
            )
        )
    return numbers


def _similarity(one: _PageNumber, other: _PageNumber) -> float:
    before = min(len(one.before), len(other.before))
    after = min(len(one.after), len(other.after))
    if before + after < MIN_CONTEXT_CHARS:
        return 0.0
    return min(
        SequenceMatcher(
            None,
            one.before[len(one.before) - before :],
            other.before[len(other.before) - before :],
            autojunk=False,
        ).ratio(),
        SequenceMatcher(None, one.after[:after], other.after[:after], autojunk=False).ratio(),
    )


def _same_place(
    number: _PageNumber, first_reading: Sequence[_PageNumber], second_reading: Sequence[_PageNumber]
) -> _PageNumber | None:
    scored = [(_similarity(number, other), other) for other in second_reading]
    best = max((score for score, _ in scored), default=0.0)
    if best < MIN_SIMILARITY:
        return None
    matches = [other for score, other in scored if score == best]
    if len({match.value for match in matches}) != 1:
        return None
    if any(_similarity(rival, matches[0]) > best for rival in first_reading):
        return None
    return matches[0]


def _compare(
    name: str,
    page: Page,
    number: _PageNumber,
    first_reading: Sequence[_PageNumber],
    again: PageReading,
) -> OcrReading:
    def not_compared(reason: str, second: str | None = None) -> OcrReading:
        return OcrReading(
            attribute=name,
            page=page.number,
            first=number.written,
            second=second,
            comparison=Comparison.not_compared,
            reason=reason,
        )

    if again.error is not None:
        return not_compared(again.error)
    match = _same_place(number, first_reading, _page_numbers(_normalize(again.text)))
    if match is None:
        return not_compared("the second reading has no single number between the same words")
    if match.value is None:
        return not_compared("the number in the second reading is unclear", match.written)
    return OcrReading(
        attribute=name,
        page=page.number,
        first=number.written,
        second=match.written,
        comparison=Comparison.agree if match.value == number.value else Comparison.differ,
    )


def _quoted_numbers(
    page_text: str, page: Span, evidence: Evidence, value: Fraction
) -> tuple[list[_PageNumber], list[_PageNumber]]:
    start = max(evidence.span.start, page.start) - page.start
    stop = min(evidence.span.end, page.end) - page.start
    first, last = len(_normalize(page_text[:start])), len(_normalize(page_text[:stop]))
    numbers = _page_numbers(_normalize(page_text))
    quoted = [n for n in numbers if n.start < last and n.stop > first and n.value == value]
    return quoted, numbers


def _readings(
    name: str,
    clause: ExtractedClause,
    document_text: str,
    pages: Sequence[Page],
    read_again: Callable[[str], PageReading],
) -> list[OcrReading]:
    evidence = clause.evidence[name]
    value = Fraction(str(getattr(clause.attributes, name)))
    readings: list[OcrReading] = []
    ocr_pages = []
    found_on_digital_page = False
    for page in pages:
        if page.span is None or not overlaps(evidence.span, page.span):
            continue
        page_text = document_text[page.span.start : page.span.end]
        quoted, numbers = _quoted_numbers(page_text, page.span, evidence, value)
        if page.image is None:
            found_on_digital_page = found_on_digital_page or bool(quoted)
            continue
        ocr_pages.append(page)
        readings += [
            _compare(name, page, number, numbers, read_again(page.image)) for number in quoted
        ]
    if readings or found_on_digital_page:
        return readings
    return [
        OcrReading(
            attribute=name,
            page=ocr_pages[0].number,
            first=evidence.quote,
            comparison=Comparison.not_compared,
            reason="the quote states this value without a number",
        )
    ]


def _note(reading: OcrReading) -> str:
    start = (
        f'Check by hand: {reading.attribute} on page {reading.page} was read as "{reading.first}"'
    )
    if reading.comparison is Comparison.differ:
        return f'{start} and as "{reading.second}"'
    return f"{start} and could not be compared: {reading.reason}"


def compare_ocr_numbers(
    clause: ExtractedClause,
    document_text: str,
    pages: Sequence[Page],
    read_again: Callable[[str], PageReading],
) -> tuple[ExtractedClause, tuple[str, ...], tuple[OcrReading, ...]]:
    readings = tuple(
        reading
        for name in ocr_key_numbers(clause, pages)
        for reading in _readings(name, clause, document_text, pages, read_again)
    )
    notes = tuple(_note(r) for r in readings if r.comparison is not Comparison.agree)
    if notes and clause.status is Status.ok:
        clause = clause.model_copy(update={"status": Status.needs_review})
    return clause, notes, readings
