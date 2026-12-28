import json
from pathlib import Path

import httpx
import pytest
from qdrant_client import QdrantClient, models

from tarot.ingest.chunk import chunk
from tarot.ingest.index import index_chunks
from tarot.ingest.parse import parse_file
from tarot.llm import LlmClient
from tarot.schemas import Chunk, ChunkingVariant, DocumentSource, Span
from tarot.schemas.extraction import ExtractedClause
from tarot.schemas.status import Status
from tarot.slice.locate import extract_document

VARIANT = ChunkingVariant.C1
VOTING = "Section 4.9 Voting. Each share has one vote on every matter."


def quoted(value: object, quote: str) -> dict[str, object]:
    return {"value": value, "quote": quote}


class Document:
    """A parsed and indexed filing, with a fake model that replies per section text."""

    def __init__(self, tmp_path: Path, *sections: str) -> None:
        path = tmp_path / "d.txt"
        path.write_text("ARTICLE IV\n" + "\n\n".join(sections) + "\n")
        parsed = parse_file(path, "d", DocumentSource.UPLOAD)
        self.text = parsed.text
        self.chunks = chunk(parsed, VARIANT, lambda t: len(t.split()))
        self.qdrant = QdrantClient(":memory:")
        index_chunks(self.qdrant, self.chunks, self._embed, {})
        self.searches: list[str] = []
        self.asked: list[str] = []

    def _embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] if "preference" in t.lower() else [0.0, 1.0] for t in texts]

    def _search_embed(self, texts: list[str]) -> list[list[float]]:
        self.searches += texts
        return self._embed(texts)

    def extract(
        self, replies: dict[str, object], *, chunks: list[Chunk] | None = None
    ) -> tuple[ExtractedClause, ...]:
        def handler(request: httpx.Request) -> httpx.Response:
            block = json.loads(request.content)["messages"][1]["content"]
            self.asked.append(block)
            reply = next((r for marker, r in replies.items() if marker in block), {})
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(reply)}}]}
            )

        return extract_document(
            self.text,
            self.chunks if chunks is None else chunks,
            document_id="d",
            client=LlmClient(httpx.Client(transport=httpx.MockTransport(handler))),
            qdrant=self.qdrant,
            embed=self._search_embed,
            variant=VARIANT,
        )

    def span_of(self, quote: str) -> Span:
        assert self.text.count(quote) == 1
        start = self.text.index(quote)
        return Span(start=start, end=start + len(quote))


A_1X = "Section 4.1 Liquidation. Series A Preferred Stock receives one times its price."
A_1X_REPLY = {"series": "Series A", "multiple": quoted(1, "one times")}


def test_heading_match_extracts_only_that_section_without_a_search(tmp_path: Path) -> None:
    document = Document(tmp_path, A_1X, VOTING)

    (clause,) = document.extract({"one times": A_1X_REPLY})

    assert (clause.status, clause.series, clause.attributes.multiple) == (Status.ok, "Series A", 1)
    assert clause.document_id == "d"
    assert clause.clause_id == "d/liquidation_preference/1"
    assert clause.evidence["multiple"].span == document.span_of("one times")
    (source,) = [c for c in document.chunks if "one times" in c.text]
    assert [(s.start, s.end, s.chunk_id) for s in clause.spans] == [
        (source.span.start, source.span.end, str(source.chunk_id))
    ]
    assert clause.spans[0].section == " › ".join(source.section_path)
    assert len(document.asked) == 1
    assert document.searches == []


A_1_5X = (
    "Section 4.2 Liquidation Preference. Series A Preferred Stock receives 1.5 times its price."
)
A_1_5X_REPLY = {"series": "Series A", "multiple": quoted(1.5, "1.5 times")}


def test_two_values_for_one_series_conflict_with_both_exact_spans(tmp_path: Path) -> None:
    document = Document(tmp_path, A_1X, A_1_5X, VOTING)

    (clause,) = document.extract({"one times": A_1X_REPLY, "1.5 times": A_1_5X_REPLY})

    assert clause.status is Status.conflict_detected
    assert clause.attributes.multiple is None
    assert clause.evidence == {}
    (conflict,) = clause.conflicts
    assert conflict.attribute == "multiple"
    assert conflict.pairs == (
        (1.0, document.span_of("one times")),
        (1.5, document.span_of("1.5 times")),
    )
    assert len(clause.spans) == 2


def test_different_values_for_different_series_are_two_ok_clauses(tmp_path: Path) -> None:
    b_2x = (
        "Section 4.2 Liquidation Preference. Series B Preferred Stock receives two times its price."
    )
    document = Document(tmp_path, A_1X, b_2x, VOTING)

    clauses = document.extract(
        {
            "one times": A_1X_REPLY,
            "two times": {"series": "Series B", "multiple": quoted(2, "two times")},
        }
    )

    assert [(c.series, c.status, c.attributes.multiple) for c in clauses] == [
        ("Series A", Status.ok, 1.0),
        ("Series B", Status.ok, 2.0),
    ]
    assert [c.clause_id for c in clauses] == [
        "d/liquidation_preference/1",
        "d/liquidation_preference/2",
    ]


@pytest.mark.parametrize(
    "variant",
    [
        "Series A Preferred Stock",
        "Series A Preferred",
        "Series A Stock",
        "Series A shares",
        "SERIES\nA",
    ],
)
def test_spellings_of_one_series_share_a_group_named_by_the_first(
    tmp_path: Path, variant: str
) -> None:
    other = f"Section 4.2 Liquidation Preference. Each {variant} receives 1.5 times its price."
    document = Document(tmp_path, A_1X, other)

    (clause,) = document.extract(
        {"one times": A_1X_REPLY, "1.5 times": A_1_5X_REPLY | {"series": variant}}
    )

    assert (clause.status, clause.series) == (Status.conflict_detected, "Series A")


@pytest.mark.parametrize(
    ("other_series", "status"),
    [
        (None, Status.needs_review),
        ("Series A-1", Status.ok),
        ("Series A-1 Preferred Stock", Status.ok),
    ],
)
def test_an_unnamed_or_different_series_is_never_merged_into_another(
    tmp_path: Path, other_series: str | None, status: Status
) -> None:
    other = (
        f"Section 4.2 Liquidation Preference. {other_series} holders receive 1.5 times its price."
    )
    document = Document(tmp_path, A_1X, other)

    clauses = document.extract(
        {"one times": A_1X_REPLY, "1.5 times": A_1_5X_REPLY | {"series": other_series}}
    )

    assert [(c.series, c.status) for c in clauses] == [
        ("Series A", status),
        (other_series, status),
    ]


ONE_X = {"multiple": quoted(1, "one times its price")}
TWO_X = {"multiple": quoted(2, "two times its price")}
THREE_X = {"multiple": quoted(3, "three times its price")}
NO_SHARE = {"participating": quoted(False, "shall not participate further")}
SHARE = {"participating": quoted(True, "shall participate with the common")}
BEFORE_COMMON = {"seniority": quoted("senior_to_common", "before the common")}
EQUAL_RANK = {"seniority": quoted("pari_passu_with_preferred", "ranks equally")}
ABOVE_PRIOR = {"seniority": quoted("senior_to_prior_preferred", "senior to all prior preferred")}

Terms = dict[str, dict[str, object]]


def extract_statements(
    tmp_path: Path, *statements: tuple[str | None, Terms]
) -> tuple[ExtractedClause, ...]:
    sections, replies = [], {}
    for number, (series, terms) in enumerate(statements, 1):
        quotes = " and ".join(str(term["quote"]) for term in terms.values())
        sections.append(f"Section 4.{number} Liquidation. {series or 'Each holder'} {quotes}.")
        replies[f"Section 4.{number} "] = {"series": series, **terms}
    return Document(tmp_path, *sections).extract(replies)


@pytest.mark.parametrize(
    ("named", "unnamed"),
    [
        (ONE_X, ONE_X),
        (ONE_X, NO_SHARE),
        (ONE_X | BEFORE_COMMON, EQUAL_RANK),
        (EQUAL_RANK, ONE_X | BEFORE_COMMON),
    ],
    ids=["same", "stated once", "compatible", "compatible, other way"],
)
def test_an_unnamed_clause_that_agrees_with_a_named_one_leaves_both_ok(
    tmp_path: Path, named: Terms, unnamed: Terms
) -> None:
    clauses = extract_statements(tmp_path, ("Series A", named), (None, unnamed))

    assert [(c.series, c.status) for c in clauses] == [
        ("Series A", Status.ok),
        (None, Status.ok),
    ]
    assert [c.evidence.keys() for c in clauses] == [named.keys(), unnamed.keys()]


@pytest.mark.parametrize("unnamed_first", [False, True])
def test_only_the_named_clause_that_differs_needs_review(
    tmp_path: Path, unnamed_first: bool
) -> None:
    statements: list[tuple[str | None, Terms]] = [("Series A", ONE_X), ("Series B", TWO_X)]
    statements.insert(0 if unnamed_first else 2, (None, TWO_X | NO_SHARE))

    clauses = extract_statements(tmp_path, *statements)

    assert {c.series: c.status for c in clauses} == {
        "Series A": Status.needs_review,
        "Series B": Status.ok,
        None: Status.needs_review,
    }
    assert {c.series: c.attributes.multiple for c in clauses} == {
        "Series A": 1.0,
        "Series B": 2.0,
        None: 2.0,
    }
    assert [c.clause_id[-1] for c in clauses] == ["1", "2", "3"]


CAPPED = {"participation_cap_multiple": quoted(3, "up to three times")}


@pytest.mark.parametrize(
    ("named", "unnamed", "named_status", "unnamed_status"),
    [
        ([ONE_X], [TWO_X, THREE_X], Status.needs_review, Status.conflict_detected),
        ([ONE_X, TWO_X], [ONE_X], Status.conflict_detected, Status.needs_review),
        ([ONE_X, TWO_X], [NO_SHARE], Status.conflict_detected, Status.ok),
        ([BEFORE_COMMON, EQUAL_RANK], [BEFORE_COMMON], Status.ok, Status.ok),
        ([EQUAL_RANK, ABOVE_PRIOR], [EQUAL_RANK], Status.conflict_detected, Status.needs_review),
        ([CAPPED, NO_SHARE], [SHARE], Status.needs_review, Status.needs_review),
        ([SHARE], [CAPPED, NO_SHARE], Status.needs_review, Status.needs_review),
    ],
    ids=[
        "unnamed in conflict",
        "named in conflict",
        "conflict on another attribute",
        "compatible seniority",
        "seniority in conflict",
        "named cap contradicts its non-participation",
        "unnamed cap contradicts its non-participation",
    ],
)
def test_every_stated_value_is_compared_even_when_the_merge_left_it_out(
    tmp_path: Path,
    named: list[Terms],
    unnamed: list[Terms],
    named_status: Status,
    unnamed_status: Status,
) -> None:
    clauses = extract_statements(
        tmp_path, *[("Series A", terms) for terms in named], *[(None, terms) for terms in unnamed]
    )

    assert [(c.series, c.status) for c in clauses] == [
        ("Series A", named_status),
        (None, unnamed_status),
    ]


BAD_QUOTE = {"series": "Series A", "multiple": quoted(1.5, "not in the block")}


@pytest.mark.parametrize("bad_first", [False, True])
def test_needs_review_is_not_hidden_by_an_ok_span(tmp_path: Path, bad_first: bool) -> None:
    document = Document(tmp_path, A_1X, A_1_5X)
    replies = {"one times": A_1X_REPLY, "1.5 times": BAD_QUOTE}
    if bad_first:
        replies = {"one times": BAD_QUOTE, "1.5 times": A_1_5X_REPLY}

    (clause,) = document.extract(replies)

    assert clause.status is Status.needs_review
    assert clause.attributes.multiple == (1.5 if bad_first else 1.0)
    assert len(clause.spans) == 2


def test_a_conflict_is_reported_even_when_another_span_needs_review(tmp_path: Path) -> None:
    third = "Section 4.3 Liquidation Rights. Series A Preferred Stock has a third statement."
    document = Document(tmp_path, A_1X, A_1_5X, third)

    (clause,) = document.extract(
        {"one times": A_1X_REPLY, "1.5 times": A_1_5X_REPLY, "third": BAD_QUOTE}
    )

    assert clause.status is Status.conflict_detected
    assert len(clause.spans) == 3


def test_equal_values_are_ok_and_a_null_keeps_the_stated_value(tmp_path: Path) -> None:
    again = (
        "Section 4.2 Liquidation Preference. Series A gets 1.0 times its price and participates."
    )
    document = Document(tmp_path, A_1X, again)

    (clause,) = document.extract(
        {
            "one times": A_1X_REPLY,
            "1.0 times": {
                "series": "Series A",
                "multiple": quoted(1.0, "1.0 times"),
                "participating": quoted(True, "participates"),
            },
        }
    )

    assert clause.status is Status.ok
    assert clause.conflicts == ()
    assert (clause.attributes.multiple, clause.attributes.participating) == (1.0, True)
    assert clause.evidence["multiple"].span == document.span_of("one times")
    assert clause.evidence["participating"].span == document.span_of("participates")
    assert len(clause.spans) == 2


def test_a_cap_and_non_participation_in_two_spans_need_review_without_either(
    tmp_path: Path,
) -> None:
    capped = "Section 4.1 Liquidation. Series A receives one times its price, up to three times."
    plain = "Section 4.2 Liquidation Preference. Series A Preferred Stock shall not participate."
    document = Document(tmp_path, capped, plain)

    (clause,) = document.extract(
        {
            "one times": A_1X_REPLY
            | {"participation_cap_multiple": quoted(3, "up to three times")},
            "not participate": {
                "series": "Series A",
                "participating": quoted(False, "shall not participate"),
            },
        }
    )

    assert clause.status is Status.needs_review
    assert clause.attributes.model_dump(exclude_none=True) == {"multiple": 1.0}
    assert clause.evidence.keys() == {"multiple"}
    assert len(clause.spans) == 2


EMPTY = "Section 4.3 Liquidation Rights. Notice shall be mailed to each holder of record."
UNTITLED = "Section 4.5 Dissolution Payments. Series A has a preference of one times its price."


def test_a_document_without_the_clause_searches_once_and_states_nothing(tmp_path: Path) -> None:
    document = Document(tmp_path, VOTING)

    (clause,) = document.extract({})

    assert clause.status is Status.missing_evidence
    assert len(document.searches) == 1
    assert clause.attributes.model_dump(exclude_none=True) == {}
    assert (clause.series, clause.spans, clause.evidence) == (None, (), {})
    assert clause.document_id == "d"
    assert clause.clause_id == "d/liquidation_preference/1"


def test_the_fallback_finds_a_clause_under_another_heading(tmp_path: Path) -> None:
    document = Document(tmp_path, VOTING, UNTITLED)

    (clause,) = document.extract({"one times": A_1X_REPLY})

    assert (clause.status, clause.series, clause.attributes.multiple) == (Status.ok, "Series A", 1)
    assert len(document.searches) == 1
    assert "liquidation preference" in document.searches[0]
    (source,) = [c for c in document.chunks if "one times" in c.text]
    assert [(s.start, s.end, s.chunk_id, s.section) for s in clause.spans] == [
        (source.span.start, source.span.end, str(source.chunk_id), " › ".join(source.section_path))
    ]


def test_an_empty_section_is_left_out_when_another_states_the_clause(tmp_path: Path) -> None:
    document = Document(tmp_path, A_1X, EMPTY)

    (clause,) = document.extract({"one times": A_1X_REPLY})

    assert clause.status is Status.ok
    assert len(clause.spans) == 1
    assert document.searches == []


def test_an_empty_heading_match_still_gets_the_fallback_without_asking_twice(
    tmp_path: Path,
) -> None:
    document = Document(tmp_path, EMPTY, UNTITLED)

    (clause,) = document.extract({"one times": A_1X_REPLY})

    assert clause.status is Status.ok
    assert len(document.searches) == 1
    assert sum("Notice shall be mailed" in block for block in document.asked) == 1


def test_a_failed_heading_match_is_evidence_so_there_is_no_fallback(tmp_path: Path) -> None:
    document = Document(tmp_path, A_1X, UNTITLED)

    (clause,) = document.extract({"Section 4.1": BAD_QUOTE})

    assert clause.status is Status.needs_review
    assert document.searches == []


def test_fallback_clauses_follow_document_order_not_search_score(tmp_path: Path) -> None:
    low_score = "Section 4.1 Dissolution Payments. Series A Preferred Stock gets 1.5 times."
    document = Document(tmp_path, low_score, UNTITLED)

    (clause,) = document.extract(
        {
            "1.5 times": A_1_5X_REPLY | {"series": "Series A Preferred Stock"},
            "one times": A_1X_REPLY,
        }
    )

    assert clause.series == "Series A Preferred Stock"
    (conflict,) = clause.conflicts
    assert [value for value, _ in conflict.pairs] == [1.5, 1.0]


def test_the_fallback_reads_at_most_five_chunks(tmp_path: Path) -> None:
    document = Document(tmp_path, *[f"Section 5.{n} Voting. Vote number {n}." for n in range(1, 9)])

    document.extract({})

    assert len(document.asked) == 5


@pytest.mark.parametrize("section", [A_1X, UNTITLED])
def test_chunks_that_do_not_match_the_document_are_rejected(tmp_path: Path, section: str) -> None:
    document = Document(tmp_path, section)
    document.text = "x" + document.text

    with pytest.raises(ValueError, match="does not match the document text"):
        document.extract({"one times": A_1X_REPLY})
    assert document.asked == []


@pytest.mark.parametrize(
    ("name", "value", "quote"),
    [
        ("participation_cap_multiple", 3.0, "up to three times"),
        ("participating", False, "shall not participate"),
    ],
)
def test_a_cap_or_non_participation_alone_is_kept(
    tmp_path: Path, name: str, value: object, quote: str
) -> None:
    section = f"Section 4.1 Liquidation. Series A Preferred Stock states {quote} of the rest."
    document = Document(tmp_path, section)

    (clause,) = document.extract({quote: {"series": "Series A", name: quoted(value, quote)}})

    assert clause.status is Status.ok
    assert clause.attributes.model_dump(exclude_none=True) == {name: value}


SENIOR = "Section 4.1 Liquidation. Series A receives one times its price before the common."
SENIOR_REPLY = A_1X_REPLY | {"seniority": quoted("senior_to_common", "before the common")}
EQUAL = "Section 4.2 Liquidation Preference. Series A Preferred Stock ranks equally."
EQUAL_REPLY = {
    "series": "Series A",
    "seniority": quoted("pari_passu_with_preferred", "ranks equally"),
}
PRIOR = "Section 4.3 Liquidation Rights. Series A is senior to all prior preferred stock."
PRIOR_REPLY = {
    "series": "Series A",
    "seniority": quoted("senior_to_prior_preferred", "senior to all prior preferred stock"),
}
SENIORITY_REPLIES = {
    "before the common": SENIOR_REPLY,
    "ranks equally": EQUAL_REPLY,
    "senior to all prior": PRIOR_REPLY,
}


@pytest.mark.parametrize("sections", [(SENIOR, EQUAL), (EQUAL, SENIOR)])
def test_ranking_before_the_common_and_equally_with_preferred_are_compatible(
    tmp_path: Path, sections: tuple[str, ...]
) -> None:
    document = Document(tmp_path, *sections)

    (clause,) = document.extract(SENIORITY_REPLIES)

    assert clause.status is Status.ok
    assert clause.attributes.model_dump(exclude_none=True) == {
        "multiple": 1.0,
        "seniority": "pari_passu_with_preferred",
    }
    assert clause.conflicts == ()
    assert clause.evidence["seniority"].span == document.span_of("ranks equally")
    assert len(clause.spans) == 2


def test_only_the_conflicting_seniority_becomes_null(tmp_path: Path) -> None:
    equal = EQUAL.replace("ranks equally", "receives one times its price and ranks equally")
    document = Document(tmp_path, equal, PRIOR)

    (clause,) = document.extract(SENIORITY_REPLIES | {"ranks equally": A_1X_REPLY | EQUAL_REPLY})

    assert clause.status is Status.conflict_detected
    assert clause.attributes.model_dump(exclude_none=True) == {"multiple": 1.0}
    (conflict,) = clause.conflicts
    assert conflict.attribute == "seniority"
    assert conflict.pairs == (
        ("pari_passu_with_preferred", document.span_of("ranks equally")),
        ("senior_to_prior_preferred", document.span_of("senior to all prior preferred stock")),
    )


def test_a_compatible_pair_does_not_hide_a_third_seniority(tmp_path: Path) -> None:
    document = Document(tmp_path, SENIOR, EQUAL, PRIOR)

    (clause,) = document.extract(SENIORITY_REPLIES)

    assert clause.status is Status.conflict_detected
    assert clause.attributes.seniority is None
    (conflict,) = clause.conflicts
    assert conflict.pairs == (
        ("senior_to_common", document.span_of("before the common")),
        ("pari_passu_with_preferred", document.span_of("ranks equally")),
        ("senior_to_prior_preferred", document.span_of("senior to all prior preferred stock")),
    )


def test_chunks_already_read_do_not_use_up_the_fallback(tmp_path: Path) -> None:
    empty = [
        f"Section 4.{n} Liquidation Preference. Notice {n} shall be mailed." for n in range(1, 7)
    ]
    low_score = "Section 4.8 Dissolution Payments. Series A gets one times its price."
    document = Document(tmp_path, *empty, low_score)

    (clause,) = document.extract({"one times": A_1X_REPLY})

    assert clause.status is Status.ok
    assert len(document.searches) == 1


def test_a_document_missing_from_the_index_is_an_error_not_missing_evidence(
    tmp_path: Path,
) -> None:
    document = Document(tmp_path, UNTITLED)
    document.qdrant.delete(f"chunks_{VARIANT}", models.Filter())

    with pytest.raises(ValueError, match="'d' has chunks but none are in the search index"):
        document.extract({"one times": A_1X_REPLY})


def test_numbered_subsections_of_a_clause_heading_are_read(tmp_path: Path) -> None:
    document = Document(
        tmp_path,
        "2. Liquidation, Dissolution or Winding Up. The following applies.",
        "2.1 Preferential Payments. Series A Preferred Stock receives one times its price.",
        "2.3 Deemed Liquidation Events. A merger is one.",
        "3.1 Voting. Each share has one vote.",
        "12.1 Notices. Notices are mailed.",
    )

    (clause,) = document.extract({"one times": A_1X_REPLY})

    assert (clause.status, clause.attributes.multiple) == (Status.ok, 1.0)
    assert document.searches == []
    asked = "".join(document.asked)
    assert "2.1 Preferential" in asked
    assert "3.1 Voting" not in asked
    assert "12.1 Notices" not in asked
