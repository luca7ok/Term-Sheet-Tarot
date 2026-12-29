import importlib
import re
from collections.abc import Callable, Sequence
from difflib import SequenceMatcher
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

from tarot.ingest.ocr import VOTES, VOTING_SHARE_RE, OcrReader, ocr_key_numbers, overlaps
from tarot.schemas import Page, Span
from tarot.schemas.extraction import Evidence, ExtractedClause, held_for_review
from tarot.schemas.ocr import Comparison, OcrReading
from tarot.slice.extract import _REFERENCE, _UNIT, _blank, _number_groups
from tarot.slice.verify import _NOT_MONEY, _SERIES, _normalize

CONTEXT_CHARS = 30
MIN_CONTEXT_CHARS = 15
MIN_SIMILARITY = 0.8

_SAME_NUMBER_GAP_RE = re.compile(r"[^A-Za-z0-9]*|\s*-?\s*(?:to|or|through|thru)\s*[$(]*", re.I)
_CLEAR_BEFORE_RE = re.compile(r"[\"(]*(?:US)?\$?")
_CLEAR_AFTER_RE = re.compile(r"[)\".,;:]*")
_FRAGMENT_RE = re.compile(r"\W+|\W*(?![aA]\W*$)(?:\w|[lIOSZ|]+)x?\W*")
_LEADING_ZERO_RE = re.compile(r"0\d")
_MULTIPLES = frozenset({"multiple", "participation_cap_multiple"})


class SecondReaderError(RuntimeError):
    pass


class PageReading(NamedTuple):
    text: str = ""
    error: str | None = None


class _PageNumber(NamedTuple):
    start: int
    stop: int
    written: str
    values: frozenset[Fraction | None]
    value: Fraction | None
    is_money: bool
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
    try:
        output = _engine()(png)
    except SecondReaderError:
        raise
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


def _number_runs(text: str) -> list[list[tuple[int, int, Fraction | None]]]:
    runs: list[list[tuple[int, int, Fraction | None]]] = []
    for start, stop, value in _number_groups(_blank(_REFERENCE, _blank(_SERIES, text))):
        if unit := _UNIT.match(text, stop):
            stop = unit.end()
        if runs and _SAME_NUMBER_GAP_RE.fullmatch(text, runs[-1][-1][1], start):
            runs[-1].append((start, stop, value))
        else:
            runs.append([(start, stop, value)])
    return runs


def _page_numbers(text: str) -> list[_PageNumber]:
    """Expects normalized text. A number is unclear, with value None, if any character beside it
    could be a part of it."""
    numbers = []
    for run in _number_runs(text):
        start, stop = run[0][0], run[-1][1]
        words_before, words_after = text[:start].split(" "), text[stop:].split(" ")
        beside = [words_before[-2]] if len(words_before) > 1 else []
        beside += [words_after[1]] if len(words_after) > 1 else []
        is_clear = (
            len(run) == 1
            and _CLEAR_BEFORE_RE.fullmatch(words_before[-1])
            and _CLEAR_AFTER_RE.fullmatch(words_after[0])
            and not any(map(_FRAGMENT_RE.fullmatch, beside))
            and not _LEADING_ZERO_RE.match(text, start)
            and not (words_before[-1].endswith("$") and _NOT_MONEY.search(text[start:stop]))
        )
        numbers.append(
            _PageNumber(
                start,
                stop,
                text[start:stop]
                if is_clear
                else words_before[-1] + text[start:stop] + words_after[0],
                frozenset(value for _, _, value in run),
                run[0][2] if is_clear else None,
                words_before[-1].endswith("$"),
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
) -> tuple[_PageNumber | None, tuple[str, ...]]:
    """Returns the one number that stands in the same place, or None and all that may do so."""
    fitting = [
        (score, other)
        for other in second_reading
        if (score := _similarity(number, other)) >= MIN_SIMILARITY
    ]
    if not fitting:
        return None, ()
    best = max(score for score, _ in fitting)
    matches = [other for score, other in fitting if score == best]
    compared = fitting if best < 1 else [(best, match) for match in matches]
    one_value = len({other.value for _, other in compared}) == 1
    claims = [_similarity(rival, matches[0]) for rival in first_reading]
    one_owner = max(claims) == best and claims.count(best) <= len(matches)
    if one_value and one_owner:
        return matches[0], ()
    return None, tuple(other.written for _, other in fitting)


def _compare(
    name: str,
    page: Page,
    number: _PageNumber,
    first_reading: Sequence[_PageNumber],
    again: PageReading,
) -> OcrReading:
    def not_compared(
        reason: str, second: str | None = None, candidates: tuple[str, ...] = ()
    ) -> OcrReading:
        return OcrReading(
            attribute=name,
            page=page.number,
            first=number.written,
            second=second,
            comparison=Comparison.not_compared,
            reason=reason,
            candidates=candidates,
        )

    if again.error is not None:
        return not_compared(again.error)
    match, candidates = _same_place(number, first_reading, _page_numbers(_normalize(again.text)))
    if candidates:
        found = ", ".join(f'"{written}"' for written in candidates)
        return not_compared(
            f"more than one place fits, the second reading has {found}", candidates=candidates
        )
    if match is None:
        return not_compared("the second reading has no number between the same words")
    same_text = name in VOTES and match.written == number.written
    if number.value is None and not same_text:
        return not_compared("the first reading is unclear", match.written)
    if match.value is None and not same_text:
        return not_compared(f'the second reading is unclear: "{match.written}"', match.written)
    return OcrReading(
        attribute=name,
        page=page.number,
        first=number.written,
        second=match.written,
        comparison=Comparison.agree if match.value == number.value else Comparison.differ,
    )


def _can_state(name: str, number: _PageNumber) -> bool:
    if number.value is None:
        return True
    if name in _MULTIPLES:
        return _NOT_MONEY.search(number.written) is not None
    return number.is_money or name != "original_issue_price"


def _is_quoted_value(name: str, number: _PageNumber, value: Fraction | None) -> bool:
    if value is None:
        return VOTING_SHARE_RE.search(number.written) is not None
    return value in number.values and _can_state(name, number)


def _quoted_numbers(
    name: str, page_text: str, page: Span, evidence: Evidence, value: Fraction | None
) -> tuple[list[_PageNumber], list[_PageNumber]]:
    start = max(evidence.span.start, page.start) - page.start
    stop = min(evidence.span.end, page.end) - page.start
    first, last = len(_normalize(page_text[:start])), len(_normalize(page_text[:stop]))
    numbers = _page_numbers(_normalize(page_text))
    quoted = [
        n for n in numbers if n.start < last and n.stop > first and _is_quoted_value(name, n, value)
    ]
    return quoted, numbers


def compare_quoted_number(
    name: str,
    value: Fraction | None,
    evidence: Evidence,
    document_text: str,
    pages: Sequence[Page],
    read_again: Callable[[str], PageReading],
) -> list[OcrReading]:
    readings: list[OcrReading] = []
    ocr_pages = []
    found_on_digital_page = False
    for page in pages:
        if page.span is None or not overlaps(evidence.span, page.span):
            continue
        page_text = document_text[page.span.start : page.span.end]
        quoted, numbers = _quoted_numbers(name, page_text, page.span, evidence, value)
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
        for reading in compare_quoted_number(
            name,
            None if name in VOTES else Fraction(str(getattr(clause.attributes, name))),
            clause.evidence[name],
            document_text,
            pages,
            read_again,
        )
    )
    notes = tuple(_note(r) for r in readings if r.comparison is not Comparison.agree)
    doubtful = {r.attribute for r in readings if r.comparison is not Comparison.agree}
    reviewed = clause if clause.conflicts else held_for_review(clause, doubtful)
    return reviewed, notes, readings
