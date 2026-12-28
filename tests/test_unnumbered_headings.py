import hashlib
import json

import pytest

from tarot.ingest.chunk import chunk
from tarot.ingest.parse import find_headings, parse_file
from tarot.retrieval.index_g1 import parsed_g1
from tarot.schemas import ChunkingVariant, DocumentSource
from tarot.synthetic import term_sheets

# Recorded on 3a04b4c, before unnumbered headings were added.
G1_HEADINGS = "e492a510144c3f654892ad9480a6bb2a5ea79a8b8c23f34887ec0f330640878d"
G1_CHUNKS = {
    ChunkingVariant.C0: "3b63d995ca382b650461c4f9f8cd66b2e8528ce0b6ad9a22565e68a89f18bc1c",
    ChunkingVariant.C1: "bbbeda789c98073d060ba02c67c448df2776d31e02769c1da0b44d81ffe6984a",
    ChunkingVariant.C2: "4334664a7963fa71cf5cb9745e339b1bf57cf225642ed8357e7fcb32d5d5c952",
}


def digest(rows: list) -> str:
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def words(text: str) -> int:
    return len(text.split())


def titles(text: str) -> list[str]:
    return [h.title for h in find_headings(text)]


def test_g1_headings_and_chunks_are_unchanged():
    docs = parsed_g1()
    assert len(docs) == 30
    headings = [
        [d.document.document_id, h.level, h.title, h.span.start, h.span.end]
        for d in docs
        for h in d.headings
    ]
    assert digest(headings) == G1_HEADINGS
    for variant, expected in G1_CHUNKS.items():
        rows = [
            [c.document_id, c.span.start, c.span.end, c.text, list(c.section_path), c.header]
            for d in docs
            for c in chunk(d, variant, words)
        ]
        assert digest(rows) == expected, variant


@pytest.mark.parametrize(
    ("line", "title"),
    [
        ("Liquidation Preference", "Liquidation Preference"),
        ("LIQUIDATION PREFERENCE:", "LIQUIDATION PREFERENCE"),
        ("  drag-along : ", "drag-along"),
        ("Board of Directors.", "Board of Directors."),
    ],
)
def test_known_title_on_its_own_line_is_a_heading(line, title):
    text = f"Intro.\n{line}\nBody."
    (heading,) = find_headings(text)
    assert (heading.title, heading.level) == (title, 2)
    assert text[heading.span.start : heading.span.end] == line.strip()


@pytest.mark.parametrize("index", range(20))
def test_synthetic_term_sheet_gives_one_heading_per_clause_title(index):
    text = term_sheets.make_doc(7, index)[1]
    assert sorted(titles(text)) == sorted(term_sheets.HEADINGS.values())


def test_one_numbered_heading_turns_the_unnumbered_rule_off():
    text = "Section 1.1 Dividends. x\nLiquidation Preference\nBody."
    assert titles(text) == ["Section 1.1 Dividends."]


@pytest.mark.parametrize(
    "above",
    [
        "The sale is approved by the",
        "approved by",
        "amounts due under",
        "Subject to the foregoing,",
    ],
)
def test_title_that_ends_a_wrapped_sentence_is_not_a_heading(above):
    assert titles(f"{above}\nBoard of Directors.\nMore.") == []


@pytest.mark.parametrize(
    "above", ["1x non-participating", "Exhibit A", "Terms follow.", "approved by the\n", ""]
)
def test_title_under_any_other_line_is_a_heading(above):
    assert titles(f"{above}\nBoard of Directors\nMore.") == ["Board of Directors"]


@pytest.mark.parametrize(
    "text",
    [
        "The liquidation preference is one times the price.",
        "Liquidation Preference 1x non-participating",
        "See Protective Provisions",
    ],
)
def test_title_inside_a_line_is_not_a_heading(text):
    assert titles(text) == []


def test_document_without_titles_parses_with_no_headings(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("A plain letter.\n\nNothing to see.")
    parsed = parse_file(path, "d1", DocumentSource.SYNTHETIC)
    assert (parsed.text, parsed.headings) == ("A plain letter.\n\nNothing to see.", ())
