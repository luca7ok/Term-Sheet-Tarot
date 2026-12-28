import json

import httpx
import pytest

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
