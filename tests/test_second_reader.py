import dataclasses
import importlib
import json

import pytest
from pydantic import ValidationError
from test_ocr_pages import (
    HASH,
    MIXED,
    SCANNED_PAGE,
    SERIES_A,
    SERIES_B,
    FakeOcr,
    deps_with,
    fake_model,
    page,
    scanned,
)
from test_parse_documents import ingest
from test_slice import quoted

from tarot import traces
from tarot.ingest import second_reader
from tarot.ingest.parse import PAGE_IMAGE_FOLDER
from tarot.ingest.second_reader import (
    PageReading,
    SecondReaderError,
    compare_ocr_numbers,
    read_page_again,
    stored_page_reader,
)
from tarot.schemas import Span, Status
from tarot.schemas.extraction import ClauseSpan, Evidence, ExtractedClause
from tarot.schemas.ocr import Comparison, OcrReading
from tarot.schemas.status import AttributeConflict
from tarot.slice.run import run_slice

pytestmark = pytest.mark.usefixtures("pdf_reader")
TEXT = "Holders of Series A Preferred receive 1.5x the original issue price before any payment."


def clause_of(text, status=Status.ok, conflicts=(), **quoted):
    evidence = {}
    for name, (_, quote) in quoted.items():
        start = text.index(quote)
        evidence[name] = Evidence(quote=quote, span=Span(start=start, end=start + len(quote)))
    return ExtractedClause(
        document_id="d",
        clause_id="d/lp/1",
        status=status,
        spans=(ClauseSpan(start=0, end=len(text), chunk_id="c1"),),
        attributes={name: value for name, (value, _) in quoted.items()},
        evidence=evidence,
        conflicts=conflicts,
    )


def compare(text, again, pages=None, clause=None, **quoted):
    clause = clause or clause_of(text, **quoted)
    pages = pages or (scanned(1, 0, len(text)),)
    return compare_ocr_numbers(clause, text, pages, lambda image: PageReading(text=again))


def reading_of(second, multiple=(1.5, "1.5x the original issue price"), text=TEXT):
    clause, notes, (reading,) = compare(text, second, multiple=multiple)
    return clause.status, notes, reading


@pytest.mark.parametrize(
    ("again", "second"),
    [
        (TEXT, "1.5x"),
        (TEXT.replace("1.5x", "1.5 times"), "1.5 times"),
        (TEXT.replace("1.5x", "150% of"), "150%"),
        (TEXT.replace("1.5x", "one and a half times"), "one and a half times"),
        (TEXT.replace(" the original ", "\nthe  original\n"), "1.5x"),
        (TEXT.replace("Preferred", "Prefened"), "1.5x"),
        (f"Exhibit 3.1\nPage 7\n{TEXT}\nInitials: 1.50", "1.5x"),
    ],
)
def test_the_same_number_written_in_another_way_agrees(again, second):
    status, notes, reading = reading_of(again)
    assert status is Status.ok
    assert notes == ()
    assert reading == OcrReading(
        attribute="multiple", page=1, first="1.5x", second=second, comparison=Comparison.agree
    )


@pytest.mark.parametrize("wrong", ["15x", "1.6x", "-1.5x", "1x", ".5x"])
def test_a_different_number_in_the_same_place_needs_review(wrong):
    status, notes, reading = reading_of(TEXT.replace("1.5x", wrong))
    assert status is Status.needs_review
    assert reading.comparison is Comparison.differ
    assert (reading.first, reading.second) == ("1.5x", wrong)
    assert notes == (f'Check by hand: multiple on page 1 was read as "1.5x" and as "{wrong}"',)


@pytest.mark.parametrize(
    "again",
    [
        "",
        TEXT.replace("1.5x ", ""),
        "The conversion price is 1.5x the redemption value on any date.",
        TEXT.replace("1.5x", "l.Sx"),
    ],
)
def test_a_number_the_second_reader_does_not_find_needs_review(again):
    status, (note,), reading = reading_of(again)
    assert status is Status.needs_review
    assert reading.comparison is Comparison.not_compared
    assert reading.second is None
    assert note.startswith('Check by hand: multiple on page 1 was read as "1.5x" and could not')


@pytest.mark.parametrize(
    ("first", "again"),
    [
        ("1x", "1. 5x"),
        ("5x", "1 .5x"),
        ("5x", "l5x"),
        ("5x", "1, 5x"),
        ("2x", "2 000x"),
    ],
)
def test_a_number_split_or_glued_in_the_second_reading_never_agrees(first, again):
    text = TEXT.replace("1.5x", first)
    status, _, reading = reading_of(
        TEXT.replace("1.5x", again), (float(first[:-1]), first), text=text
    )
    assert status is Status.needs_review
    assert reading.comparison is not Comparison.agree


TWO_SERIES = (
    "Holders of Series A-1 Preferred receive 1.5x the original issue price.\n"
    "Holders of Series A-2 Preferred receive 3x the original issue price."
)
SWAPPED = "\n".join(reversed(TWO_SERIES.split("\n")))


@pytest.mark.parametrize("again", [TWO_SERIES, SWAPPED])
@pytest.mark.parametrize(("value", "quote"), [(1.5, "receive 1.5x"), (3.0, "receive 3x")])
def test_a_repeated_number_is_matched_by_its_words_not_its_position(again, value, quote):
    status, _, reading = reading_of(again, (value, quote), text=TWO_SERIES)
    assert status is Status.ok
    assert reading.second == quote.removeprefix("receive ")


def test_swapped_values_between_two_series_differ():
    swapped = TWO_SERIES.replace("1.5x", "@").replace("3x", "1.5x").replace("@", "3x")
    status, _, reading = reading_of(swapped, (1.5, "receive 1.5x"), text=TWO_SERIES)
    assert status is Status.needs_review
    assert reading.second == "3x"


def test_a_missing_number_is_not_matched_to_its_neighbour():
    first = TWO_SERIES.replace("3x", "1.5x")
    again = TWO_SERIES.split("\n")[0]
    quote = "receive 1.5x the original issue price."
    text = first
    start = text.rindex(quote)
    clause = clause_of(text, multiple=(1.5, quote))
    evidence = Evidence(quote=quote, span=Span(start=start, end=start + len(quote)))
    clause = clause.model_copy(update={"evidence": {"multiple": evidence}})
    reviewed, _, (reading,) = compare(text, again, clause=clause)
    assert reviewed.status is Status.needs_review
    assert reading.comparison is Comparison.not_compared


def test_the_same_words_twice_with_different_numbers_cannot_be_compared():
    line = (
        "Each holder of Preferred Stock is then entitled to receive 1.5x the original issue price."
    )
    again = f"{line}\n{line.replace('1.5x', '2x')}"
    status, _, reading = reading_of(again, (1.5, "1.5x"), text=line)
    assert status is Status.needs_review
    assert reading.comparison is Comparison.not_compared


def test_a_number_without_enough_words_around_it_cannot_be_compared():
    status, _, reading = reading_of("2x cap", (2.0, "2x"), text="2x cap")
    assert status is Status.needs_review
    assert reading.comparison is Comparison.not_compared


def test_a_multiple_stated_without_a_number_cannot_be_compared():
    text = "Holders receive an amount equal to the original issue price before Common Stock."
    quote = "an amount equal to the original issue price"
    status, (note,), reading = reading_of(text, (1.0, quote), text=text)
    assert status is Status.needs_review
    assert reading.first == quote
    assert note.endswith("the quote states this value without a number")


def test_every_key_number_is_compared_and_one_difference_is_enough():
    text = "Series A receives two (2) times the original issue price of $2.50 per share."
    again = text.replace("$2.50", "$2.80")
    clause, notes, readings = compare(
        text,
        again,
        multiple=(2.0, "two (2) times the original issue price"),
        original_issue_price=(2.5, "original issue price of $2.50 per share"),
    )
    assert clause.status is Status.needs_review
    assert [(r.attribute, r.comparison) for r in readings] == [
        ("multiple", Comparison.agree),
        ("original_issue_price", Comparison.differ),
    ]
    assert notes == (
        'Check by hand: original_issue_price on page 1 was read as "2.50" and as "2.80"',
    )


def test_agreement_does_not_remove_another_reason_for_review():
    doubtful = clause_of(TEXT, Status.needs_review, multiple=(1.5, "1.5x"))
    reviewed, notes, _ = compare(TEXT, TEXT, clause=doubtful)
    assert (reviewed, notes) == (doubtful, ())


@pytest.mark.parametrize("again", [TEXT, TEXT.replace("1.5x", "15x"), ""])
def test_a_conflict_stays_a_conflict(again):
    pairs = ((True, Span(start=0, end=7)), (False, Span(start=8, end=10)))
    conflict = AttributeConflict(attribute="participating", pairs=pairs)
    clause = clause_of(TEXT, Status.conflict_detected, (conflict,), multiple=(1.5, "1.5x"))
    reviewed, _, _ = compare(TEXT, again, clause=clause)
    assert reviewed == clause


def never(image):
    raise AssertionError(f"{image} was read again")


@pytest.mark.parametrize(
    "pages",
    [
        (page(1, start=0, end=len(TEXT)),),
        (page(1, start=0, end=50), scanned(2, 50, len(TEXT))),
        (scanned(1, 0, 38), page(2, start=38, end=len(TEXT))),
    ],
)
def test_a_number_on_a_digital_page_is_not_read_again(pages):
    clause = clause_of(TEXT, multiple=(1.5, "receive 1.5x the original issue price"))
    assert compare_ocr_numbers(clause, TEXT, pages, never) == (clause, (), ())


def test_only_the_page_with_the_number_is_read_again():
    text = f"{TEXT}\n{TEXT.replace('1.5x', '3x')}"
    cut = len(TEXT)
    pages = (scanned(1, 0, cut), scanned(2, cut + 1, len(text)))
    asked = []

    def read_again(image):
        asked.append(image)
        return PageReading(text=text[cut + 1 :])

    clause = clause_of(text, multiple=(3.0, "3x"))
    _, _, (reading,) = compare_ocr_numbers(clause, text, pages, read_again)
    assert asked == [f"{HASH}-page-2.png"]
    assert (reading.page, reading.comparison) == (2, Comparison.agree)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"comparison": "agree"}, "two readings"),
        ({"comparison": "differ"}, "two readings"),
        ({"comparison": "not_compared"}, "reason is required"),
        ({"comparison": "agree", "second": "2x", "reason": "x"}, "reason is required"),
        ({"comparison": "agree", "second": "2x", "page": 0}, "greater than or equal to 1"),
    ],
)
def test_reading_rejects(fields, message):
    with pytest.raises(ValidationError, match=message):
        OcrReading.model_validate({"attribute": "multiple", "page": 1, "first": "2x"} | fields)


def test_a_page_image_is_read_once(tmp_path):
    (tmp_path / "p.png").write_bytes(b"image")
    ocr = FakeOcr("text")
    read = stored_page_reader(tmp_path, ocr)
    assert read("p.png") == read("p.png") == PageReading(text="text")
    assert ocr.images == [b"image"]


def test_a_missing_image_or_reader_is_reported_once_and_not_hidden(tmp_path):
    (tmp_path / "p.png").write_bytes(b"image")
    calls = []

    def broken(png):
        calls.append(png)
        raise SecondReaderError("no model")

    read = stored_page_reader(tmp_path, broken)
    assert read("gone.png").error == (
        "the page image could not be opened: No such file or directory"
    )
    assert (
        read("p.png").error
        == read("p.png").error
        == ("the second reader is not available: no model")
    )
    assert len(calls) == 1


def test_a_failed_second_reader_needs_review():
    clause = clause_of(TEXT, multiple=(1.5, "1.5x"))
    pages = (scanned(1, 0, len(TEXT)),)
    reviewed, (note,), _ = compare_ocr_numbers(
        clause, TEXT, pages, lambda image: PageReading(error="no model")
    )
    assert reviewed.status is Status.needs_review
    assert note.endswith("could not be compared: no model")


@pytest.fixture
def fresh_engine():
    second_reader._engine.cache_clear()
    yield
    second_reader._engine.cache_clear()


def test_without_the_documents_extra_the_error_names_it(monkeypatch, fresh_engine):
    def missing(name):
        raise ImportError(name)

    monkeypatch.setattr(importlib, "import_module", missing)
    with pytest.raises(SecondReaderError, match="uv sync --extra documents"):
        read_page_again(b"image")


@pytest.mark.parametrize(("lines", "text"), [(("a", "b"), "a\nb"), (None, "")])
def test_read_page_again_joins_the_lines(monkeypatch, lines, text):
    class Output:
        txts = lines

    monkeypatch.setattr(second_reader, "_engine", lambda: lambda png: Output)
    assert read_page_again(b"image") == text


def test_an_engine_failure_is_a_second_reader_error(monkeypatch):
    def fails(png):
        raise RuntimeError("out of memory")

    monkeypatch.setattr(second_reader, "_engine", lambda: fails)
    with pytest.raises(SecondReaderError, match="RapidOCR failed: out of memory"):
        read_page_again(b"image")


PARTICIPATING_PAGE = SCANNED_PAGE.replace("share in the rest", "participate")
PARTICIPATING_B = SERIES_B | {"participating": quoted(True, "participate with the Common Stock")}
REPLIES = {"Series B Preferred receive": PARTICIPATING_B, "Series A Preferred": SERIES_A}


def run_mixed(tmp_path, second):
    deps = dataclasses.replace(deps_with(tmp_path, FakeOcr(PARTICIPATING_PAGE)), second_ocr=second)
    ingest(tmp_path, deps, "mixed.pdf", MIXED)
    client = fake_model(REPLIES)
    readings = run_slice("mine", "r1", deps, client, deal=None, runs=deps.runs)
    checks = [r for r in traces.read("r1", deps.runs) if r.step == "ocr_check"]
    return readings, checks


def test_two_readings_that_agree_are_scored_and_traced(tmp_path):
    second = FakeOcr(PARTICIPATING_PAGE)
    (_, series_b), (check,) = run_mixed(tmp_path, second)
    assert series_b.status is Status.ok
    assert series_b.sheet is not None
    (image,) = (tmp_path / PAGE_IMAGE_FOLDER).iterdir()
    assert second.images == [image.read_bytes()]
    assert (check.clause_id, check.status) == (series_b.clause.clause_id, Status.ok)
    (reading,) = check.output["readings"]
    assert (reading["first"], reading["second"]) == ("two times", "two times")


def test_two_readings_that_differ_block_the_score_and_are_both_traced(tmp_path):
    second = FakeOcr(PARTICIPATING_PAGE.replace("two times", "ten times"))
    (series_a, series_b), (check,) = run_mixed(tmp_path, second)
    assert series_a.status is Status.ok
    assert series_b.status is Status.needs_review
    assert series_b.sheet is None
    assert series_b.notes == (
        'Check by hand: multiple on page 2 was read as "two times" and as "ten times"',
    )
    assert check.status is Status.needs_review
    assert json.loads(check.model_dump_json())["output"]["readings"] == [
        {
            "attribute": "multiple",
            "page": 2,
            "first": "two times",
            "second": "ten times",
            "comparison": "differ",
            "reason": None,
        }
    ]
