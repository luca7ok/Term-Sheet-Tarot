import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_slice import FilingWithFakeModel

from tarot.llm import LlmClient
from tarot.schemas.extraction import ClauseSpan, ExtractedClause
from tarot.schemas.status import Status
from tarot.slice.extract import extract_span


def read(text: str, *replies: dict[str, tuple[object, str]]) -> tuple[ExtractedClause, list[str]]:
    retry_messages: list[str] = []
    answers = iter(replies if len(replies) > 1 else replies * 2)

    def handler(request: httpx.Request) -> httpx.Response:
        messages = json.loads(request.content)["messages"]
        retry_messages.extend(m["content"] for m in messages[3:])
        reply = {name: {"value": v, "quote": quote} for name, (v, quote) in next(answers).items()}
        content = json.dumps(reply)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    client = LlmClient(httpx.Client(transport=httpx.MockTransport(handler)))
    span = ClauseSpan(start=0, end=len(text), chunk_id="c-1")
    clause = extract_span(text, span, document_id="d", clause_id="d/lp", client=client)
    return clause, retry_messages


def supports(name: str, value: object, quote: str, text: str | None = None) -> bool:
    clause, _ = read(text or quote, {name: (value, quote)})
    assert clause.status in (Status.ok, Status.needs_review)
    assert (clause.status is Status.ok) == (name in clause.evidence)
    return clause.status is Status.ok


MULTIPLE, CAP = "multiple", "participation_cap_multiple"
PRICE = "the Original Issue Price"
UP_TO_3X = f"one times {PRICE}, up to three times"


@pytest.mark.parametrize(
    ("name", "quote", "stated", "wrong"),
    [
        (MULTIPLE, f"one times {PRICE}", 1.0, 3.0),
        (MULTIPLE, f"1.5x {PRICE}", 1.5, 1.0),
        (MULTIPLE, f"1.5 times {PRICE}", 1.5, 5.0),
        (MULTIPLE, f"one and one-half times {PRICE}", 1.5, 1.0),
        (MULTIPLE, f"one (1) times {PRICE}", 1.0, 2.0),
        (MULTIPLE, f"100% of {PRICE}", 1.0, 100.0),
        (MULTIPLE, f"one hundred percent (100%) of {PRICE}", 1.0, 100.0),
        (MULTIPLE, UP_TO_3X, 1.0, 3.0),
        (CAP, UP_TO_3X, 3.0, 1.0),
        (CAP, f"shall not receive more than three (3) times {PRICE}", 3.0, 1.0),
        (CAP, "a maximum of 2.5x", 2.5, 2.0),
    ],
)
def test_the_value_must_be_the_number_of_that_attribute(
    name: str, quote: str, stated: float, wrong: float
) -> None:
    assert supports(name, stated, quote)
    assert not supports(name, wrong, quote)


@pytest.mark.parametrize(
    ("name", "quote", "text", "values"),
    [
        (MULTIPLE, "one or two times, as the case may be", None, (1.0, 2.0)),
        (MULTIPLE, "two (3) times", None, (2.0, 3.0)),
        (MULTIPLE, "1,000 times the aggregate amount paid on Common Stock", None, (1000.0,)),
        (MULTIPLE, "60% of the outstanding shares", None, (0.6,)),
        (MULTIPLE, f"8% of {PRICE} per annum", None, (0.08,)),
        (MULTIPLE, "at least two times", None, (2.0,)),
        (MULTIPLE, "three times", "one times the price, up to three times", (3.0,)),
        (MULTIPLE, "one times", "twenty-one times the price", (1.0,)),
        (CAP, "three times", None, (3.0,)),
    ],
)
def test_a_number_the_code_cannot_give_to_the_attribute_needs_review(
    name: str, quote: str, text: str | None, values: tuple[float, ...]
) -> None:
    assert not any(supports(name, value, quote, text) for value in values)


ISSUE_PRICE = "original_issue_price"
PRICED = f"1.5 times {PRICE} of $2.00"
C2_FILING = (
    "an amount equal to $3.00 per share of Series C-2 Preferred Stock, plus dividends divided by "
    "$1.50 per share, as adjusted for any stock splits (the “Series C-2 Original Cost”)"
)
ON_CHANGE_OF_CONTROL = f"(A) otherwise, 100%, or (B) on a Change of Control, 110%, of {PRICE}"
EQUAL = f"an amount equal to {PRICE}"


@pytest.mark.parametrize(
    ("name", "quote", "stated", "wrong"),
    [
        (MULTIPLE, PRICED, 1.5, 2.0),
        (ISSUE_PRICE, PRICED, 2.0, 1.5),
        (ISSUE_PRICE, "“Original Issue Price” shall mean $1.00 per share", 1.0, 2.0),
        (ISSUE_PRICE, C2_FILING, 1.5, 3.0),
        (MULTIPLE, f"subject to Section 2.1(a), three times {PRICE}", 3.0, 2.1),
        (MULTIPLE, f"for each share of Series A-1, one times {PRICE}", 1.0, 2.0),
        (MULTIPLE, EQUAL, 1.0, 2.0),
        (MULTIPLE, "equal to the sum of (i) the Series D-1 Original Purchase Price", 1.0, 3.0),
    ],
)
def test_prices_references_and_an_unmultiplied_price(
    name: str, quote: str, stated: float, wrong: float
) -> None:
    assert supports(name, stated, quote)
    assert not supports(name, wrong, quote)


@pytest.mark.parametrize(
    ("name", "quote", "text", "value"),
    [
        (ISSUE_PRICE, "equal to $3.00 per share", None, 3.0),
        (ISSUE_PRICE, f"equal to {PRICE} plus $3.00", None, 3.0),
        (MULTIPLE, "an amount equal to the Series A Liquidation Preference", None, 1.0),
        (MULTIPLE, EQUAL, f"two times {EQUAL}", 1.0),
        (MULTIPLE, EQUAL, f"{EQUAL} multiplied by 1.5", 1.0),
        (MULTIPLE, EQUAL, f"{EQUAL} times two", 1.0),
        (MULTIPLE, EQUAL, f"the product of two and {EQUAL}", 1.0),
        (MULTIPLE, EQUAL, f"half of {EQUAL}", 1.0),
        (MULTIPLE, PRICE, f"110% of {PRICE}", 1.0),
        (MULTIPLE, f"an amount equal to 110% of {PRICE}", None, 1.0),
        (MULTIPLE, "Section 2.1", None, 2.1),
        (MULTIPLE, "110%, of the Original Issue Price", ON_CHANGE_OF_CONTROL, 1.1),
    ],
)
def test_an_unnamed_price_or_a_price_with_another_multiplier_needs_review(
    name: str, quote: str, text: str | None, value: float
) -> None:
    assert not supports(name, value, quote, text)


PARTICIPATING, SENIORITY, DIVIDENDS = "participating", "seniority", "dividends_included"
BALANCE = "The balance of any proceeds shall be distributed pro rata to holders of"
COMMON_ONLY = "the remaining assets shall be distributed among the holders of Common Stock"


@pytest.mark.parametrize(
    ("quote", "stated"),
    [
        ("shall not participate further", False),
        ("shall not be entitled to any further participation in any distribution", False),
        ("shall have no right or claim to any of the remaining assets", False),
        ("the “Series H Liquidation Preference”, and no more", False),
        (COMMON_ONLY, False),
        (f"{BALANCE} Common Stock", False),
        (f"{COMMON_ONLY} and Series A Preferred Stock", True),
        ("distributed ratably among the holders of Common Stock and Series A Preferred", True),
        ("shall participate with the Common Stock", True),
    ],
)
def test_participation_must_have_the_polarity_of_the_quote(quote: str, stated: bool) -> None:
    assert supports(PARTICIPATING, stated, quote)
    assert not supports(PARTICIPATING, not stated, quote)


@pytest.mark.parametrize(
    ("quote", "text", "value"),
    [
        ("participate further", "The holders shall not participate further.", True),
        (COMMON_ONLY, f"{COMMON_ONLY} and Series A Preferred Stock.", False),
        (f"{BALANCE} Common Stock and Series A Preferred Stock", None, False),
        (f"{BALANCE} Series A Preferred Stock and Common Stock", None, False),
        (f"{BALANCE} Common Stock", f"{BALANCE} Common Stock and Series A Preferred", False),
        (f"{BALANCE} Common Stock", f"{BALANCE} Common Stock, as converted", False),
        ("shall receive the preference", None, True),
        ("shall receive the preference", None, False),
        ("shall participate, but shall not participate further", None, True),
        ("an aggregate amount and no more than three times the price", None, False),
    ],
)
def test_a_cut_silent_or_mixed_participation_quote_needs_review(
    quote: str, text: str | None, value: bool
) -> None:
    assert not supports(PARTICIPATING, value, quote, text)


COMMON, PRIOR, PARI, JUNIOR = (
    "senior_to_common",
    "senior_to_prior_preferred",
    "pari_passu_with_preferred",
    "junior_to_prior_preferred",
)
G1_SENIORITY = {"senior": PRIOR, "pari_passu": PARI, "junior": JUNIOR}
BEFORE = "prior and in preference to any distribution of any assets to the holders of"
SERIES_A_HOLDERS_NEXT = (
    "After payment of all amounts to be paid to the Series B Holders under ARTICLE IVC.4.1.1, "
    "the Series A Holders shall be entitled to be paid"
)
AFTER_B = "After payment in full of the Series B Preferred Stock, the holders of Series A Preferred"


@pytest.mark.parametrize(
    ("name", "quote", "stated", "wrong"),
    [
        (SENIORITY, f"{BEFORE} Common Stock", COMMON, PRIOR),
        (SENIORITY, f"{BEFORE} the Common Stock, for each share of Series A", COMMON, PRIOR),
        (SENIORITY, f"{BEFORE} Series A Preferred Stock or Common Stock", PRIOR, COMMON),
        (SENIORITY, f"{BEFORE} Common Stock, Series A Preferred Stock", PRIOR, COMMON),
        (SENIORITY, "on a pari passu basis with each other", PARI, PRIOR),
        (SENIORITY, f"{AFTER_B} shall be entitled to receive", JUNIOR, COMMON),
        (SENIORITY, SERIES_A_HOLDERS_NEXT, JUNIOR, PRIOR),
        (DIVIDENDS, "plus any declared but unpaid dividends", "declared_unpaid_only", "cumulative"),
        (DIVIDENDS, "all accrued and unpaid dividends", "cumulative", "declared_unpaid_only"),
        (DIVIDENDS, "all accumulated but unpaid dividends", "cumulative", "none"),
        (DIVIDENDS, "without any declared dividends", "none", "declared_unpaid_only"),
    ],
)
def test_a_choice_needs_a_phrase_of_its_own_list(
    name: str, quote: str, stated: str, wrong: str
) -> None:
    assert supports(name, stated, quote)
    assert not supports(name, wrong, quote)


@pytest.mark.parametrize(
    ("name", "quote", "text", "value"),
    [
        (SENIORITY, f"{AFTER_B} shall be entitled to receive, {BEFORE} Common Stock", None, JUNIOR),
        (SENIORITY, f"{BEFORE} Common Stock", f"{BEFORE} Common Stock or Series A Stock", COMMON),
        (SENIORITY, "prior and in preference", None, COMMON),
        (SENIORITY, "any other security ranking junior to the Series C Preferred", None, JUNIOR),
        (
            SENIORITY,
            "before any payment on Junior Stock ranking junior to the Series Z",
            None,
            PRIOR,
        ),
        (SENIORITY, "holders of stock ranking on a parity with the Series A", None, PARI),
        (SENIORITY, "the Holders and holders of Pari Passu Securities", None, PARI),
        (SENIORITY, "no distribution shall be made on Parity Stock", None, PARI),
        (SENIORITY, "all other series, which rank on a parity with the Series A", None, PARI),
        (SENIORITY, "all other series, that rank on a parity with the Series A", None, PARI),
        (SENIORITY, "After payment in full of the Series A Preferred Stock", None, JUNIOR),
        (DIVIDENDS, "non-cumulative dividends", None, "none"),
        (DIVIDENDS, "declared but unpaid dividends and accrued dividends", None, "cumulative"),
    ],
)
def test_a_choice_with_no_phrase_or_two_kinds_of_phrase_needs_review(
    name: str, quote: str, text: str | None, value: str
) -> None:
    assert not supports(name, value, quote, text)


UNSUPPORTED = {MULTIPLE: (3.0, UP_TO_3X)}
SUPPORTED = {MULTIPLE: (1.0, UP_TO_3X)}


def test_a_supported_second_reply_is_ok_and_the_retry_gives_a_fixed_reason() -> None:
    clause, retry = read(UP_TO_3X, UNSUPPORTED, SUPPORTED)

    assert clause.status is Status.ok
    assert clause.attributes.multiple == 1.0
    assert "multiple: the quote does not clearly state this number" in retry[-1]
    assert "3.0" not in retry[-1] and UP_TO_3X not in retry[-1]


def test_two_unsupported_replies_need_review_and_keep_no_value() -> None:
    clause, retry = read(UP_TO_3X, UNSUPPORTED)

    assert clause.status is Status.needs_review
    assert clause.attributes.multiple is None
    assert len(retry) == 1


def test_evidence_keeps_the_original_characters_and_null_is_not_checked() -> None:
    quote = "one\u00a0times the\nOriginal Issue Price"
    clause, _ = read(f"Pay {quote}.", {MULTIPLE: (1.0, quote)})

    assert clause.status is Status.ok
    assert clause.evidence[MULTIPLE].quote == quote
    assert clause.attributes.participating is None


def test_an_unsupported_value_gets_no_score_and_no_card(tmp_path) -> None:
    section = f"Section 4.1 Liquidation. Series A receives {UP_TO_3X}, and no more."
    reply = {
        "series": "Series A",
        "multiple": {"value": 3, "quote": UP_TO_3X},
        "participating": {"value": False, "quote": "and no more"},
    }
    filing = FilingWithFakeModel(tmp_path, {"one times": reply}, section)

    (reading,) = filing.run()

    assert reading.status is Status.needs_review
    assert (reading.sheet, reading.paragraph) == (None, None)
    assert filing.steps() == ["extract"]


GOLDEN = Path(__file__).parents[1] / "data/golden"
LOCKED_FILINGS = set((GOLDEN / "g2_qa/test_documents.txt").read_text().split())


def g1_clauses() -> Iterator[tuple[str, dict[str, object]]]:
    for task in json.loads((GOLDEN / "g1_extraction/g1.json").read_text()):
        if task["data"]["document_id"] in LOCKED_FILINGS:
            continue
        labels: dict[str, dict[str, Any]] = defaultdict(dict)
        for item in task["annotations"][0]["result"]:
            labels[item["id"]][item["from_name"]] = item["value"]
        for label in labels.values():
            if "seniority" not in label:
                continue
            span = next(value for value in label.values() if "labels" in value)
            yield (
                task["data"]["text"][span["start"] : span["end"]],
                {
                    MULTIPLE: label["multiple"]["number"],
                    PARTICIPATING: label["participating"]["choices"] == ["true"],
                    SENIORITY: G1_SENIORITY[label["seniority"]["choices"][0]],
                },
            )


def sentences_and_their_comma_parts(text: str) -> set[str]:
    sentences = re.split(r"(?<=\.)\s+", text)
    parts = [part for sentence in sentences for part in re.split(r"(?<=,)\s+", sentence)]
    return {piece.strip() for piece in sentences + parts} - {""}


def test_g1_values_are_accepted_where_stated_and_wrong_values_never() -> None:
    accepted: Counter[str] = Counter()
    clauses = list(g1_clauses())
    for text, gold in clauses:
        wrong = {MULTIPLE: gold[MULTIPLE] * 1.1, PARTICIPATING: not gold[PARTICIPATING]}
        found: set[str] = set()
        for quote in sentences_and_their_comma_parts(text):
            right_reply = {name: (value, quote) for name, value in gold.items()}
            wrong_reply = {name: (value, quote) for name, value in wrong.items()}
            found |= read(text, right_reply)[0].evidence.keys()
            assert read(text, wrong_reply)[0].evidence == {}, quote
        accepted.update(found)

    assert len(clauses) == 45
    assert accepted == {MULTIPLE: 8, PARTICIPATING: 14, SENIORITY: 26}


ON_CHANGE = "two times in a Change of Control"
ONE_TIMES = f"one times {PRICE}"
TWO_SERIES = "Original Issue Price means $1.00 for Series A and $2.00 for Series B"


@pytest.mark.parametrize(
    ("name", "quote", "text", "value"),
    [
        (ISSUE_PRICE, f"{PRICE} of $1.", f"{PRICE} of $1.50 per share", 1.0),
        (ISSUE_PRICE, TWO_SERIES, None, 1.0),
        (ISSUE_PRICE, "Original Issue Price means $1.00", TWO_SERIES, 1.0),
        (MULTIPLE, "1x", "1x, or 2x on a Change of Control", 1.0),
        (MULTIPLE, "two times", "one or two times, as the case may be", 2.0),
        (MULTIPLE, "2x", "between 1x and 2x", 2.0),
        (MULTIPLE, ONE_TIMES, f"{ONE_TIMES} (or {ON_CHANGE})", 1.0),
        (MULTIPLE, ONE_TIMES, f"{ONE_TIMES}, or {ON_CHANGE}", 1.0),
        (MULTIPLE, "two times", f"{ONE_TIMES}, or {ON_CHANGE}", 2.0),
        (MULTIPLE, f"100% of {PRICE}", f"100% of {PRICE} (or 110% in a Change of Control)", 1.0),
        (MULTIPLE, f"not exceed the greater of $5.00 and three times {PRICE}", None, 3.0),
        (MULTIPLE, f"not to exceed, with the preference, three times {PRICE}", None, 3.0),
        (MULTIPLE, "participating with a 3x total cap", None, 3.0),
        (MULTIPLE, f"The Conversion Price shall be equal to {PRICE}", None, 1.0),
        (MULTIPLE, f"fifty percent of {PRICE}", f"one hundred fifty percent of {PRICE}", 0.5),
        (CAP, "up to 100% of the assets of the Corporation", None, 1.0),
        (CAP, "dividends at a maximum of 8% per annum", None, 0.08),
    ],
)
def test_a_number_that_is_cut_optional_or_about_something_else_needs_review(
    name: str, quote: str, text: str | None, value: float
) -> None:
    assert not supports(name, value, quote, text)


@pytest.mark.parametrize("rest", [", up to three times such price", " and Series B gets two times"])
def test_a_later_cap_or_another_series_does_not_hide_a_clear_multiple(rest: str) -> None:
    assert supports(MULTIPLE, 1.0, ONE_TIMES, f"Series A receives {ONE_TIMES}{rest}")


NOT_PARTICIPATING = "shall not participate"
AFTER_SECTION = "After payment of the amounts in Section 3(a), the holders shall receive"


@pytest.mark.parametrize(
    ("name", "quote", "text", "value"),
    [
        (PARTICIPATING, "shall not, after payment of the preference, participate", None, True),
        (PARTICIPATING, "participate", "No holder of Acme Inc. stock shall participate", True),
        (PARTICIPATING, "participating", "are excluded from participating in the assets", True),
        (PARTICIPATING, "participate", "shall cease to participate in the assets", True),
        (PARTICIPATING, "participate", "waives any right to participate", True),
        (PARTICIPATING, "and no more", "one times, and no more than three times", False),
        (PARTICIPATING, "The Common Stock shall not participate", None, False),
        (PARTICIPATING, "shall share, not non-participating", None, False),
        (PARTICIPATING, NOT_PARTICIPATING, f"{NOT_PARTICIPATING} except as converted", False),
        (PARTICIPATING, NOT_PARTICIPATING, f"{NOT_PARTICIPATING} until Series B is paid", False),
        (PARTICIPATING, "no further right to participate except as converted", None, False),
        (SENIORITY, "The Common Stock shall rank junior to the Series A Preferred", None, JUNIOR),
        (SENIORITY, "junior to the Series A", "Common Stock is junior to the Series A", JUNIOR),
        (SENIORITY, f"{BEFORE} Common Stock", f"{AFTER_SECTION}, {BEFORE} Common Stock", COMMON),
        (SENIORITY, f"{BEFORE} Common Stock other than Series H Preferred", None, COMMON),
        (SENIORITY, "prior to the Series A Original Issue Date", None, PRIOR),
        (SENIORITY, "before the Series A Preferred Stock is converted", None, PRIOR),
        (SENIORITY, "before the Common Stock is delisted", None, COMMON),
        (DIVIDENDS, "No dividends shall be paid on Common Stock", None, "none"),
        (DIVIDENDS, "accrued dividends", "accrued dividends, to the extent declared", "cumulative"),
    ],
)
def test_wording_that_is_denied_conditional_or_about_other_stock_needs_review(
    name: str, quote: str, text: str | None, value: object
) -> None:
    assert not supports(name, value, quote, text)
