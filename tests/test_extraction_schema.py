import json
import re

import pytest
from pydantic import TypeAdapter, ValidationError

from tarot.ontology.clauses import LiquidationPreference, Seniority
from tarot.schemas import AttributeConflict, RowError, RunId, Span, Status
from tarot.schemas.extraction import (
    ClauseSpan,
    DividendsIncluded,
    Evidence,
    ExtractedClause,
    LiquidationPreferenceAttributes,
    to_gold,
)

ATTRIBUTES = {
    "multiple": 1.5,
    "participating": True,
    "participation_cap_multiple": 3.0,
    "seniority": "senior_to_common",
    "dividends_included": "declared_unpaid_only",
    "original_issue_price": 1.00,
}
QUOTES = {
    "multiple": "one and one-half (1.5) times the Original Issue Price",
    "participating": "distributed ratably among the holders of Common Stock and Series A "
    "Preferred Stock on an as-converted basis",
    "participation_cap_multiple": "shall not receive more than three (3) times the Original "
    "Issue Price",
    "seniority": "prior and in preference to any distribution to the holders of Common Stock",
    "dividends_included": "plus any declared but unpaid dividends",
    "original_issue_price": '"Original Issue Price" shall mean $1.00 per share',
}
A, B = {"start": 0, "end": 5}, {"start": 10, "end": 15}


def evidence_for(names):
    return {
        n: {"quote": QUOTES[n], "span": {"start": 1000, "end": 1000 + len(QUOTES[n])}}
        for n in names
    }


def payload(status="ok", attributes=ATTRIBUTES, **overrides):
    """The §3.2 example plus status, document_id and evidence spans."""
    return {
        "document_id": "demo-charter-01",
        "clause_id": "demo-charter-01/liq-pref-A",
        "clause_type": "liquidation_preference",
        "series": "Series A",
        "status": status,
        "spans": [
            {"chunk_id": "c-8812", "section": "B.2.1", "start": 1043, "end": 1290},
            {"chunk_id": "c-8812", "section": "B.2.2", "start": 1291, "end": 1491},
        ],
        "attributes": attributes,
        "evidence": evidence_for(attributes),
        "conflicts": [],
        "confidence": 0.93,
    } | overrides


def build(*args, **kwargs):
    return ExtractedClause.model_validate(payload(*args, **kwargs))


def without(*names):
    return {k: v for k, v in ATTRIBUTES.items() if k not in names}


def conflict(attribute="multiple", pairs=((1.0, A), (1.5, B))):
    return {"attribute": attribute, "pairs": [list(p) for p in pairs]}


def rejects(message, *args, **kwargs):
    with pytest.raises(ValidationError, match=re.escape(message)):
        build(*args, **kwargs)


def test_spec_example_round_trips_through_json():
    data = payload()
    clause = ExtractedClause.model_validate_json(json.dumps(data))
    assert json.loads(clause.model_dump_json()) == data
    assert ExtractedClause.model_validate_json(clause.model_dump_json()) == clause


@pytest.mark.parametrize("field", ["document_id", "clause_id"])
def test_handles_are_required_and_non_empty(field):
    data = payload()
    del data[field]
    with pytest.raises(ValidationError, match="Field required"):
        ExtractedClause.model_validate(data)
    rejects("at least 1 character", **{field: ""})


def test_status_is_required_known_and_extra_fields_are_rejected():
    data = payload()
    del data["status"]
    with pytest.raises(ValidationError, match="Field required"):
        ExtractedClause.model_validate(data)
    rejects("Input should be 'ok'", status="unknown")
    rejects("Extra inputs are not permitted", score=80)


@pytest.mark.parametrize("run_id", ["a", "run-1", "a" * 64])
def test_run_id_accepts(run_id):
    assert TypeAdapter(RunId).validate_python(run_id) == run_id


@pytest.mark.parametrize("run_id", ["", "../x", "a/b", "-a", "Run", "a\n", "a" * 65, 1])
def test_run_id_rejects(run_id):
    with pytest.raises(ValidationError, match="should match pattern|valid string"):
        TypeAdapter(RunId).validate_python(run_id)


def test_missing_evidence():
    clause = build("missing_evidence", {}, spans=[], series=None, confidence=None)
    assert clause.attributes == LiquidationPreferenceAttributes()
    assert ExtractedClause.model_validate_json(clause.model_dump_json()) == clause
    rejects("missing_evidence allows no attributes", "missing_evidence", {"multiple": 1.0})


def test_ok_needs_an_attribute():
    rejects("ok needs at least one attribute", "ok", {})


def test_conflict_keeps_both_pairs_and_the_other_attributes():
    clause = build("conflict_detected", without("multiple"), conflicts=[conflict()])
    assert clause.conflicts[0].pairs == (
        (1.0, Span(start=0, end=5)),
        (1.5, Span(start=10, end=15)),
    )
    assert clause.attributes.multiple is None
    assert clause.attributes.participating is True
    assert ExtractedClause.model_validate_json(clause.model_dump_json()) == clause


@pytest.mark.parametrize(
    ("attribute", "values"),
    [
        ("participating", (True, False)),
        ("seniority", ("senior_to_common", "junior_to_prior_preferred")),
    ],
)
def test_conflict_on_bool_and_enum(attribute, values):
    pairs = tuple(zip(values, (A, B), strict=True))
    attributes = without(attribute, "participation_cap_multiple")
    clause = build("conflict_detected", attributes, conflicts=[conflict(attribute, pairs)])
    assert tuple(v for v, _ in clause.conflicts[0].pairs) == values
    assert ExtractedClause.model_validate_json(clause.model_dump_json()) == clause


@pytest.mark.parametrize(
    ("message", "conflicts"),
    [
        ("conflicts are required", []),
        ("at least 2 items", [conflict(pairs=((1.0, A),))]),
        ("needs two different values", [conflict(pairs=((1.0, A), (1.0, B)))]),
        ("needs two different values", [conflict(pairs=((1, A), (1.0, B)))]),
        ("only one conflict entry", [conflict(), conflict()]),
        ("Extra inputs are not permitted", [conflict("multiplier")]),
        ("valid number", [conflict(pairs=(("1x", A), (1.5, B)))]),
        ("greater than 0", [conflict(pairs=((0.0, A), (1.5, B)))]),
        ("finite number", [conflict(pairs=((float("nan"), A), (1.5, B)))]),
    ],
)
def test_conflict_rejects(message, conflicts):
    rejects(message, "conflict_detected", without("multiple"), conflicts=conflicts)


def test_conflicting_attribute_must_be_null():
    rejects("must be null", "conflict_detected", conflicts=[conflict()])


@pytest.mark.parametrize("status", ["ok", "needs_review"])
def test_conflicts_only_allowed_for_conflict_detected(status):
    rejects("only for it", status, without("multiple"), conflicts=[conflict()])


def test_attribute_conflict_stands_alone():
    data = conflict()
    assert AttributeConflict.model_validate(data).model_dump(mode="json") == data


def test_needs_review_keeps_what_passed():
    clause = build("needs_review", without("multiple"))
    assert clause.status is Status.needs_review
    assert clause.attributes.participation_cap_multiple == 3.0
    assert build("needs_review", {}).evidence == {}


def test_attributes_and_evidence_must_match():
    rejects("disagree on ['multiple']", evidence=evidence_for(without("multiple")))
    rejects(
        "disagree on ['multiple']", attributes=without("multiple"), evidence=evidence_for(QUOTES)
    )


@pytest.mark.parametrize("name", ["multiple", "participation_cap_multiple", "original_issue_price"])
@pytest.mark.parametrize(
    ("value", "message"),
    [
        (0, "greater than 0"),
        (-1, "greater than 0"),
        ("1.5", "valid number"),
        (True, "valid number"),
        (float("inf"), "finite number"),
        (float("nan"), "finite number"),
    ],
)
def test_numbers_are_strict_and_positive(name, value, message):
    with pytest.raises(ValidationError, match=message):
        LiquidationPreferenceAttributes.model_validate({name: value})


@pytest.mark.parametrize(
    ("attributes", "message"),
    [
        ({"participating": "yes"}, "valid boolean"),
        ({"participating": 1}, "valid boolean"),
        ({"seniority": "senior"}, "Input should be 'senior_to_common'"),
        ({"dividends_included": "all"}, "Input should be 'none'"),
        ({"participation_cap_multiple": 3.0, "participating": False}, "is not allowed when"),
    ],
)
def test_attributes_reject(attributes, message):
    with pytest.raises(ValidationError, match=message):
        LiquidationPreferenceAttributes.model_validate(attributes)


def test_smallest_multiple_and_cap_with_unknown_participation():
    assert LiquidationPreferenceAttributes(multiple=0.01).multiple == 0.01
    attributes = LiquidationPreferenceAttributes(participation_cap_multiple=3.0)
    assert attributes.participating is None


@pytest.mark.parametrize("confidence", [0, 1])
def test_confidence_bounds(confidence):
    assert build(confidence=confidence).confidence == confidence


@pytest.mark.parametrize(
    ("confidence", "message"),
    [
        (-0.01, "greater than or equal to 0"),
        (1.01, "less than or equal to 1"),
        ("0.9", "valid number"),
    ],
)
def test_confidence_rejects(confidence, message):
    with pytest.raises(ValidationError, match=message):
        build(confidence=confidence)


def test_evidence_is_verbatim_at_document_offsets():
    text = "Preamble. one (1) times the\nOriginal Issue Price."
    quote = "one (1) times the\nOriginal"
    start = text.index(quote)
    span = Span(start=start, end=start + len(quote))
    evidence = Evidence(quote=quote, span=span)
    assert evidence.is_verbatim(text)
    assert not evidence.is_verbatim(" " + text)
    assert not evidence.is_verbatim(text[: span.end - 1])
    assert not Evidence(quote=quote.replace("\n", " "), span=span).is_verbatim(text)
    assert not Evidence(quote=quote.upper(), span=span).is_verbatim(text)


@pytest.mark.parametrize("quote", ["", "abcd", "abcdef"])
def test_evidence_quote_must_fill_its_span(quote):
    with pytest.raises(ValidationError, match="does not match span length"):
        Evidence(quote=quote, span=Span(start=0, end=5))


@pytest.mark.parametrize(
    ("seniority", "sole_series", "expected"),
    [
        ("senior_to_prior_preferred", False, Seniority.senior),
        ("pari_passu_with_preferred", False, Seniority.pari_passu),
        ("junior_to_prior_preferred", False, Seniority.junior),
        ("junior_to_prior_preferred", True, Seniority.junior),
        ("senior_to_common", True, Seniority.pari_passu),
    ],
)
def test_to_gold_maps(seniority, sole_series, expected):
    clause = build(attributes=ATTRIBUTES | {"seniority": seniority})
    assert to_gold(clause, sole_series) == LiquidationPreference(
        multiple=1.5, participating=True, cap=3.0, seniority=expected
    )


def test_to_gold_is_none_when_uncertain():
    assert to_gold(build(), sole_series=False) is None  # senior_to_common


@pytest.mark.parametrize("name", ["multiple", "participating", "seniority"])
def test_to_gold_is_none_when_a_required_attribute_is_null(name):
    assert to_gold(build(attributes=without(name)), sole_series=True) is None


def test_to_gold_is_none_unless_ok():
    # the cap was dropped or disputed, so mapping would wrongly report "uncapped"
    attributes = without("participation_cap_multiple")
    disputed = conflict("participation_cap_multiple", ((2.0, A), (3.0, B)))
    assert to_gold(build("needs_review", attributes), sole_series=True) is None
    clause = build("conflict_detected", attributes, conflicts=[disputed])
    assert to_gold(clause, sole_series=True) is None
    assert to_gold(build("missing_evidence", {}), sole_series=True) is None


def test_row_error():
    data = {"row": 1, "column": "shares", "message": "not a number: '1,000'"}
    assert RowError.model_validate(data).model_dump() == data


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ({"row": 0}, "greater than or equal to 1"),
        ({"row": "1"}, "valid integer"),
        ({"column": ""}, "at least 1 character"),
        ({"message": ""}, "at least 1 character"),
    ],
)
def test_row_error_rejects(bad, message):
    with pytest.raises(ValidationError, match=message):
        RowError.model_validate({"row": 1, "column": "shares", "message": "bad"} | bad)


def test_every_conflict_and_every_pair_is_checked():
    attributes = without("multiple", "original_issue_price")
    bad_second = conflict("original_issue_price", ((1.0, A), (-1.0, B)))
    rejects("greater than 0", "conflict_detected", attributes, conflicts=[conflict(), bad_second])
    bad_third = conflict(pairs=((1.0, A), (1.5, B), ("2x", A)))
    rejects("valid number", "conflict_detected", without("multiple"), conflicts=[bad_third])
    rejects(
        "'original_issue_price' must be null",
        "conflict_detected",
        without("multiple"),
        conflicts=[conflict(), conflict("original_issue_price")],
    )


def test_disputed_false_value_must_still_be_null():
    attributes = without("participation_cap_multiple") | {"participating": False}
    disputed = conflict("participating", ((True, A), (False, B)))
    rejects("must be null", "conflict_detected", attributes, conflicts=[disputed])


def test_missing_evidence_rejects_conflicts():
    rejects("only for it", "missing_evidence", {}, conflicts=[conflict()])


def test_three_pairs_where_two_agree_are_all_kept():
    data = conflict(pairs=((1.0, A), (1.0, B), (1.5, {"start": 20, "end": 25})))
    assert AttributeConflict.model_validate(data).model_dump(mode="json") == data


def test_attribute_conflict_alone_rejects_nan():
    with pytest.raises(ValidationError, match="finite number"):
        AttributeConflict.model_validate(conflict(pairs=((float("nan"), A), (1.5, B))))


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ({"start": 0, "end": 5}, "Field required"),
        ({"chunk_id": "", "start": 0, "end": 5}, "at least 1 character"),
        ({"chunk_id": "c", "start": 5, "end": 5}, "must be greater than start"),
    ],
)
def test_clause_span_rejects(bad, message):
    with pytest.raises(ValidationError, match=message):
        ClauseSpan.model_validate(bad)


def test_other_clause_types_are_rejected():
    rejects("Input should be", clause_type="founder_vesting")


@pytest.mark.parametrize("value", ["none", "declared_unpaid_only", "cumulative"])
def test_every_dividends_value_is_accepted(value):
    attributes = LiquidationPreferenceAttributes.model_validate({"dividends_included": value})
    assert attributes.dividends_included is DividendsIncluded(value)


@pytest.mark.parametrize("sole_series", [True, False])
def test_to_gold_non_participating_uncapped(sole_series):
    attributes = without("participation_cap_multiple") | {
        "participating": False,
        "seniority": "pari_passu_with_preferred",
    }
    assert to_gold(build(attributes=attributes), sole_series) == LiquidationPreference(
        multiple=1.5, participating=False, cap=None, seniority=Seniority.pari_passu
    )


def test_ok_needs_a_clause_span():
    rejects("ok needs at least one clause span", spans=[])
    assert len(build(spans=payload()["spans"][:1]).spans) == 1
    assert build("needs_review", spans=[]).spans == ()


def test_conflict_needs_two_distinct_spans():
    with pytest.raises(ValidationError, match="needs two different spans"):
        AttributeConflict.model_validate(conflict(pairs=((1.0, A), (1.5, A))))
    data = conflict(pairs=((1.0, A), (1.5, A), (1.5, B)))
    assert len(AttributeConflict.model_validate(data).pairs) == 3
