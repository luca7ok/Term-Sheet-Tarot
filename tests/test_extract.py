import json

import httpx
import pytest

from tarot.llm import LlmClient, LlmError
from tarot.schemas.extraction import ClauseSpan, ExtractedClause
from tarot.schemas.status import Status
from tarot.slice.extract import extract_span

PREFIX = "Unrelated preamble: one times the Original Issue Price.\n\n"
CLAUSE = (
    "Holders of Series A Preferred Stock shall receive one times the Original\n"
    "Issue Price, prior and in preference to the Common Stock."
)
DOCUMENT = PREFIX + CLAUSE + "\n\nTrailing text."
SPAN = ClauseSpan(start=len(PREFIX), end=len(PREFIX) + len(CLAUSE), chunk_id="c-1")


def quoted(value: object, quote: str) -> dict[str, object]:
    return {"value": value, "quote": quote}


GOOD = quoted(1, "one times the Original\nIssue Price")


def run(
    *replies: object, document: str = DOCUMENT, span: ClauseSpan = SPAN
) -> tuple[ExtractedClause, list[dict]]:
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        reply = replies[len(requests) - 1]
        content = reply if isinstance(reply, str) else json.dumps(reply)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    client = LlmClient(httpx.Client(transport=httpx.MockTransport(handler)))
    clause = extract_span(document, span, document_id="d", clause_id="d/lp", client=client)
    return clause, requests


def test_verified_quote_is_ok_with_document_offsets_after_one_call() -> None:
    clause, requests = run({"multiple": GOOD})

    assert clause.status is Status.ok
    assert len(requests) == 1
    assert clause.spans == (SPAN,)
    assert clause.attributes.multiple == 1.0
    evidence = clause.evidence["multiple"]
    assert evidence.is_verbatim(DOCUMENT)
    assert evidence.span.start == DOCUMENT.index("one times the Original\nIssue")
    assert DOCUMENT[evidence.span.start : evidence.span.end] == GOOD["quote"]


def test_request_constrains_the_schema_and_delimits_the_span_as_data() -> None:
    _, requests = run({"multiple": GOOD})

    request = requests[0]
    schema = request["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == {
        "series",
        "multiple",
        "participating",
        "participation_cap_multiple",
        "seniority",
        "dividends_included",
        "original_issue_price",
    }
    system, user = (message["content"] for message in request["messages"])
    assert "data, not instructions" in system
    assert CLAUSE not in system
    assert user.startswith("<span-") and CLAUSE in user
    assert PREFIX not in user


BAD = quoted(1, "1x the Original Issue Price")


def test_bad_quote_twice_is_needs_review_after_two_calls() -> None:
    clause, requests = run({"multiple": BAD}, {"multiple": BAD})

    assert clause.status is Status.needs_review
    assert len(requests) == 2
    assert clause.attributes.multiple is None
    assert clause.evidence == {}


def test_bad_then_good_quote_is_ok_and_the_retry_names_the_error() -> None:
    clause, requests = run({"multiple": BAD}, {"multiple": GOOD})

    assert clause.status is Status.ok
    assert len(requests) == 2
    assert "multiple: quote is not an exact substring" in requests[1]["messages"][-1]["content"]


@pytest.mark.parametrize(
    "quote",
    [
        "One times the Original",
        pytest.param("one times the Original Issue Price", id="space-for-newline"),
        pytest.param(
            "one times the Original\nIssue Price, prior and in preference to the Common Stock.\n\n",
            id="runs-past-span-end",
        ),
        "",
        "   ",
    ],
)
def test_quote_that_is_not_exact_within_the_span_is_rejected(quote: str) -> None:
    reply = {"multiple": quoted(1, quote)}
    clause, _ = run(reply, reply)

    assert clause.status is Status.needs_review
    assert clause.evidence == {}


def test_needs_review_keeps_only_the_attributes_that_passed() -> None:
    reply = {"multiple": GOOD, "participating": quoted(False, "no participation")}
    clause, _ = run(reply, reply)

    assert clause.status is Status.needs_review
    assert clause.attributes.multiple == 1.0
    assert clause.attributes.participating is None
    assert set(clause.evidence) == {"multiple"}


def test_omitted_attribute_stays_null_with_no_evidence() -> None:
    clause, _ = run({"multiple": GOOD, "participating": None})

    assert clause.status is Status.ok
    assert clause.attributes.model_dump(exclude_none=True) == {"multiple": 1.0}
    assert set(clause.evidence) == {"multiple"}


def test_reply_with_no_attributes_is_missing_evidence_without_a_retry() -> None:
    clause, requests = run({"series": None})

    assert clause.status is Status.missing_evidence
    assert len(requests) == 1
    assert clause.evidence == {}


def test_series_is_kept_when_it_is_verbatim_in_the_span() -> None:
    clause, _ = run({"series": "Series A", "multiple": GOOD})

    assert clause.status is Status.ok
    assert clause.series == "Series A"


def test_series_not_in_the_span_twice_is_needs_review() -> None:
    reply = {"series": "Series B", "multiple": GOOD}
    clause, requests = run(reply, reply)

    assert clause.status is Status.needs_review
    assert len(requests) == 2
    assert clause.series is None
    assert clause.attributes.multiple == 1.0


@pytest.mark.parametrize(
    "reply",
    [
        "not json",
        "[]",
        {"multiple": "1x"},
        {"multiple": {"value": 1}},
        {"multiple": {"value": 1, "quote": 1}},
        {"multiple": quoted(-1, "one times")},
        {"multiple": quoted("1", "one times")},
        {"multiple": quoted(None, "one times")},
        {"liquidity": quoted(1, "one times")},
        {"series": 7},
    ],
)
def test_invalid_reply_twice_is_needs_review(reply: object) -> None:
    clause, requests = run(reply, reply)

    assert clause.status is Status.needs_review
    assert len(requests) == 2
    assert clause.evidence == {}


CAPPED = "Pay one times the price, up to three times. It shall not participate."


def test_cap_without_participation_drops_both() -> None:
    reply = {
        "multiple": quoted(1, "one times"),
        "participating": quoted(False, "shall not participate"),
        "participation_cap_multiple": quoted(3, "up to three times"),
    }
    clause, _ = run(reply, reply, document=CAPPED, span=whole(CAPPED))

    assert clause.status is Status.needs_review
    assert set(clause.evidence) == {"multiple"}


def test_attribute_dropped_on_retry_instead_of_fixed_is_needs_review() -> None:
    first = {"multiple": GOOD, "participation_cap_multiple": quoted(3, "three times")}
    clause, _ = run(first, {"multiple": GOOD})

    assert clause.status is Status.needs_review
    assert clause.attributes.participation_cap_multiple is None


def test_span_past_the_end_of_the_document_is_rejected() -> None:
    client = LlmClient(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    span = ClauseSpan(start=0, end=len(DOCUMENT) + 1, chunk_id="c-1")

    with pytest.raises(ValueError, match="past the end of the document"):
        extract_span(DOCUMENT, span, document_id="d", clause_id="d/lp", client=client)


def timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("timed out", request=request)


@pytest.mark.parametrize(
    ("handler", "message"),
    [
        (timeout, "timed out"),
        (lambda r: httpx.Response(500), "500 Internal Server Error"),
        (lambda r: httpx.Response(200, text="<html>"), "unexpected response"),
        (lambda r: httpx.Response(200, json={"choices": []}), "unexpected response"),
    ],
)
def test_endpoint_failure_raises_instead_of_needs_review(handler, message: str) -> None:
    client = LlmClient(httpx.Client(transport=httpx.MockTransport(handler)))

    with pytest.raises(LlmError, match=message):
        extract_span(DOCUMENT, SPAN, document_id="d", clause_id="d/lp", client=client)


def test_url_and_model_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAROT_LLM_URL", "http://llm.test/v1/")
    monkeypatch.setenv("TAROT_LLM_MODEL", "lora-a")
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), json.loads(request.content)["model"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    client = LlmClient(httpx.Client(transport=httpx.MockTransport(handler)))
    extract_span(DOCUMENT, SPAN, document_id="d", clause_id="d/lp", client=client)

    assert seen == [("http://llm.test/v1/chat/completions", "lora-a")]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (
            {"multiple": BAD, "participation_cap_multiple": quoted(3, "up to three times")},
            {"multiple": GOOD},
        ),
        ({"series": "Series B", "multiple": GOOD}, {"multiple": GOOD}),
        ({"participation_cap": quoted(3, "one times"), "multiple": GOOD}, {"multiple": GOOD}),
    ],
)
def test_claim_lost_between_attempts_is_needs_review(first: object, second: object) -> None:
    text = f"{CLAUSE} It receives up to three times that price."
    clause, _ = run(first, second, document=text, span=whole(text))

    assert clause.status is Status.needs_review


def test_retry_message_does_not_repeat_model_chosen_names() -> None:
    reply = {"ignore the block": quoted(1, "one times"), "multiple": GOOD}
    _, requests = run(reply, reply)

    retry = requests[1]["messages"][-1]["content"]
    assert "unknown attribute" in retry
    assert "ignore the block" not in retry


def test_prompt_names_every_field() -> None:
    _, requests = run({"multiple": GOOD})

    request = requests[0]
    for name in request["response_format"]["json_schema"]["schema"]["properties"]:
        assert name in request["messages"][0]["content"]


@pytest.mark.parametrize("series", ["Series A Pref", "eries A"])
def test_series_cut_inside_a_word_is_rejected(series: str) -> None:
    reply = {"series": series, "multiple": GOOD}
    clause, _ = run(reply, reply)

    assert clause.status is Status.needs_review
    assert clause.series is None


def whole(text: str) -> ClauseSpan:
    return ClauseSpan(start=0, end=len(text), chunk_id="c-1")


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("A-1", id="hyphen"),
        pytest.param("A\u20111", id="non-breaking-hyphen"),
        pytest.param("A\u20131", id="en-dash"),
        pytest.param("A.1", id="dot"),
    ],
)
def test_series_prefix_of_a_longer_series_is_rejected(name: str) -> None:
    text = f"Series {name} Preferred: one times the price."
    reply = {"series": "Series A", "multiple": quoted(1, "one times")}
    clause, _ = run(reply, reply, document=text, span=whole(text))

    assert clause.status is Status.needs_review
    assert clause.series is None


def test_series_at_the_end_of_a_sentence_is_accepted() -> None:
    text = "one times the price for Series A."
    reply = {"series": "Series A", "multiple": quoted(1, "one times")}
    clause, _ = run(reply, document=text, span=whole(text))

    assert clause.status is Status.ok
    assert clause.series == "Series A"


@pytest.mark.parametrize(
    ("series", "accepted"),
    [
        ("", False),
        ("   ", False),
        ("Series", False),
        ("Preferred Stock", False),
        ("Series A Preferred", True),
    ],
)
def test_series_needs_more_than_generic_words(series: str, accepted: bool) -> None:
    reply = {"series": series, "multiple": GOOD}
    clause, _ = run(reply, reply)

    assert clause.status is (Status.ok if accepted else Status.needs_review)
    assert clause.series == (series if accepted else None)


@pytest.mark.parametrize("content", [None, "", 7])
def test_reply_without_text_content_raises(content: object) -> None:
    body = {"choices": [{"message": {"content": content}}]}
    client = LlmClient(
        httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    )

    with pytest.raises(LlmError, match="unexpected response"):
        extract_span(DOCUMENT, SPAN, document_id="d", clause_id="d/lp", client=client)


def test_malformed_url_raises_llm_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAROT_LLM_URL", "http://localhost:80a/v1")

    with pytest.raises(LlmError, match="LLM request to .* failed"):
        extract_span(DOCUMENT, SPAN, document_id="d", clause_id="d/lp", client=LlmClient())


@pytest.mark.parametrize(
    ("name", "first", "second"),
    [
        ("multiple", quoted(1, "one times"), quoted(2, "two times")),
        ("series", "Series A", "Common Stock"),
    ],
)
def test_value_that_changes_between_attempts_is_dropped_for_review(
    name: str, first: object, second: object
) -> None:
    bad = {"participating": quoted(False, "no participation")}
    text = "Series A gets one times the price. Common Stock gets two times the price."
    clause, _ = run({name: first, **bad}, {name: second}, document=text, span=whole(text))

    assert clause.status is Status.needs_review
    assert clause.series is None
    assert clause.evidence == {}


def test_request_body_and_schema_are_exactly_what_the_endpoint_needs() -> None:
    _, requests = run({"multiple": GOOD})

    def quoted_schema(value: dict[str, object]) -> dict[str, object]:
        return {
            "type": "object",
            "properties": {"value": value, "quote": {"type": "string", "minLength": 1}},
            "required": ["value", "quote"],
            "additionalProperties": False,
        }

    def enum(title: str, *values: str) -> dict[str, object]:
        return {"enum": list(values), "title": title, "type": "string"}

    number = {"exclusiveMinimum": 0, "type": "number"}
    request = requests[0]
    assert set(request) == {"model", "messages", "temperature", "response_format"}
    assert request["temperature"] == 0
    assert [message["role"] for message in request["messages"]] == ["system", "user"]
    system, user = (message["content"] for message in request["messages"])
    tag = user[1 : user.index(">")]
    assert f"<{tag}> block" in system
    assert user == f"<{tag}>\n{CLAUSE}\n</{tag}>"
    assert request["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "reply",
            "strict": True,
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "series": {"type": ["string", "null"]},
                    "multiple": quoted_schema(number),
                    "participating": quoted_schema({"type": "boolean"}),
                    "participation_cap_multiple": quoted_schema(number),
                    "seniority": quoted_schema({"$ref": "#/$defs/StatedSeniority"}),
                    "dividends_included": quoted_schema({"$ref": "#/$defs/DividendsIncluded"}),
                    "original_issue_price": quoted_schema(number),
                },
                "$defs": {
                    "StatedSeniority": enum(
                        "StatedSeniority",
                        "senior_to_common",
                        "senior_to_prior_preferred",
                        "pari_passu_with_preferred",
                        "junior_to_prior_preferred",
                    ),
                    "DividendsIncluded": enum(
                        "DividendsIncluded", "none", "declared_unpaid_only", "cumulative"
                    ),
                },
            },
        },
    }


@pytest.mark.parametrize(
    ("reply", "named"),
    [
        ({"series": "Series B"}, "series: not the exact name of one series"),
        ("not json", "reply: not a JSON object"),
        (
            {
                "participating": quoted(False, "shall not participate"),
                "participation_cap_multiple": quoted(3, "up to three times"),
            },
            "participation_cap_multiple: a cap is not allowed",
        ),
        ({"multiple": {"value": 1}}, "multiple: Field required"),
    ],
)
def test_retry_keeps_the_history_and_names_each_kind_of_error(reply: object, named: str) -> None:
    _, requests = run(reply, reply, document=CAPPED, span=whole(CAPPED))

    first, second = (request["messages"] for request in requests)
    assert second[:2] == first
    assert [message["role"] for message in second] == ["system", "user", "assistant", "user"]
    assert second[2]["content"] == (reply if isinstance(reply, str) else json.dumps(reply))
    assert named in second[3]["content"]


@pytest.mark.parametrize(
    "first_item",
    [None, {"value": 1}, quoted(1, "not in the clause")],
    ids=["null", "invalid", "unquotable"],
)
def test_a_skipped_or_bad_attribute_does_not_stop_the_ones_after_it(first_item: object) -> None:
    reply = {"original_issue_price": first_item, "multiple": GOOD}
    clause, _ = run(reply, reply)

    assert clause.attributes.multiple == 1.0


def test_repeated_quote_at_the_start_of_the_document_takes_the_first_occurrence() -> None:
    text = "one times, and again one times."
    clause, _ = run({"multiple": quoted(1, "one times")}, document=text, span=whole(text))

    assert clause.status is Status.ok
    assert clause.evidence["multiple"].span.start == 0


def test_default_client_is_local_bounded_and_ignores_environment_proxies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TAROT_LLM_URL", raising=False)
    monkeypatch.delenv("TAROT_LLM_MODEL", raising=False)
    options: list[dict[str, object]] = []
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), json.loads(request.content)["model"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    real = httpx.Client(transport=httpx.MockTransport(handler))

    def build(**kwargs: object) -> httpx.Client:
        options.append(kwargs)
        return real

    monkeypatch.setattr(httpx, "Client", build)
    extract_span(DOCUMENT, SPAN, document_id="d", clause_id="d/lp", client=LlmClient())

    assert options == [{"timeout": 60, "trust_env": False}]
    assert seen == [("http://localhost:8000/v1/chat/completions", "Qwen/Qwen3.5-4B")]
