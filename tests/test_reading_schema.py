import json
import re
from decimal import localcontext

import pytest
from pydantic import ValidationError
from test_extraction_schema import conflict, payload, without

from tarot.schemas.extraction import ExtractedClause
from tarot.schemas.reading import (
    Card,
    Check,
    CheckFailure,
    Claim,
    FactSheet,
    Paragraph,
    VerifierReport,
)
from tarot.schemas.scoring import PayoutResult, RuleResult

BASE = ["LP-BASE", 20]
# the §3.3 worked example
RULES = {
    "score": 50,
    "fired": [["LP-BASE", 20], ["LP-MULT", 15], ["LP-PART", 20], ["LP-CAP", -5]],
    "base_rule_ids": ["LP-BASE"],
    "deviations": ["multiple", "participating"],
    "worse_than_benchmark": True,
    "rules_version": "0.1",
}
PAYOUT = {
    "exit_value": "10000000",
    "payouts": {"series_a": "6800000", "common": "3200000"},
    "benchmark_payouts": {"series_a": "4000000", "common": "6000000"},
    "difference": {"series_a": "2800000", "common": "-2800000"},
}
CARD = {"suit": "pentacles", "rank": 5, "orientation": "reversed"}
SHEET = {"clause": payload(), "rule_result": RULES, "card": CARD, "payout": PAYOUT}
MULTIPLE = {"kind": "attribute", "name": "multiple"}
CLAIM = {"text": "The multiple is 1.5x.", "source": MULTIPLE}
PARAGRAPH = {"claims": [CLAIM], "is_fallback": False}
FAILURE = {"check": "number", "message": "2.0x is not a known value"}


def rejects(message, model, data):
    with pytest.raises(ValidationError, match=re.escape(message)):
        model.model_validate_json(json.dumps(data))


@pytest.mark.parametrize(
    "model, data",
    [
        (RuleResult, RULES),
        (PayoutResult, PAYOUT),
        (Card, CARD),
        (FactSheet, SHEET),
        (FactSheet, SHEET | {"payout": None}),  # no deal numbers were given
        (Claim, CLAIM),
        (Paragraph, PARAGRAPH),
        (CheckFailure, FAILURE),
        (VerifierReport, {"passed": True, "failures": []}),
        (VerifierReport, {"passed": False, "failures": [FAILURE]}),
    ],
)
def test_spec_example_round_trips_and_every_field_is_required(model, data):
    result = model.model_validate_json(json.dumps(data))
    assert json.loads(result.model_dump_json()) == data
    assert model.model_validate_json(result.model_dump_json()) == result
    for field in data:
        rejects(f"{field}\n  Field required", model, {k: v for k, v in data.items() if k != field})


def test_score_bounds():
    for points, score in ((-20, 0), (-21, 0), (80, 100), (81, 100)):  # clamped at both ends
        data = RULES | {"fired": [BASE, ["LP-X", points]], "worse_than_benchmark": points > 0}
        assert RuleResult.model_validate(data | {"score": score}).score == score
    rejects("greater than or equal to 0", RuleResult, RULES | {"score": -1})
    rejects("less than or equal to 100", RuleResult, RULES | {"score": 101})


@pytest.mark.parametrize(
    "fired, score, deviations, worse",
    [
        ([BASE], 20, [], False),
        ([BASE], 20, ["multiple"], False),  # founder-friendly: 0.5x differs but is not worse
        ([BASE, ["LP-CAP", -5], ["LP-X", 0]], 15, ["multiple"], False),
        ([BASE, ["LP-X", 1]], 21, ["multiple"], True),
        ([BASE, ["LP-DIV", 10]], 30, [], True),  # worse without any benchmark deviation
    ],
)
def test_worse_than_benchmark_only_when_a_non_base_rule_adds_points(
    fired, score, deviations, worse
):
    data = RULES | {"fired": fired, "score": score, "deviations": deviations}
    result = RuleResult.model_validate(data | {"worse_than_benchmark": worse})
    assert result.deviations == tuple(deviations)
    message = f"worse_than_benchmark must be {worse}"
    rejects(message, RuleResult, data | {"worse_than_benchmark": not worse})


def test_base_rule_ids_must_have_fired():
    # a typo here would count LP-BASE as a non-base rule
    rejects("base rules ['LP-BSE'] did not fire", RuleResult, RULES | {"base_rule_ids": ["LP-BSE"]})


@pytest.mark.parametrize(
    "message, change",
    [
        ("score must be 50", {"score": 49}),
        ("score must be 50", {"score": 99}),
        ("fired\n  Tuple should have at least 1 item", {"fired": []}),
        ("base_rule_ids\n  Tuple should have at least 1 item", {"base_rule_ids": []}),
        ("rule ids must not repeat", {"fired": [BASE, ["LP-X", 15], ["LP-X", 15]]}),
        ("rule ids must not repeat", {"base_rule_ids": ["LP-BASE", "LP-BASE"]}),
        ("valid integer", {"score": "50"}),
        ("valid integer", {"fired": [["LP-BASE", "50"]]}),
        ("valid boolean", {"worse_than_benchmark": "yes"}),
        ("at least 1 character", {"rules_version": ""}),
        ("should match pattern", {"rules_version": "  "}),
        ("at least 1 character", {"fired": [["", 50]]}),
        ("should match pattern", {"fired": [["  ", 50]]}),
        ("should match pattern", {"base_rule_ids": ["  "]}),
    ],
)
def test_rule_result_rejects(message, change):
    rejects(message, RuleResult, RULES | change)


@pytest.mark.parametrize(
    "message, change",
    [
        ("greater than or equal to 0", {"exit_value": "-1"}),
        (
            "greater than or equal to 0",
            {"payouts": {"series_a": "10000001", "common": "-1"}},
        ),
        (
            "greater than or equal to 0",
            {"benchmark_payouts": {"series_a": "10000001", "common": "-1"}},
        ),
        ("finite number", {"exit_value": "NaN"}),
        ("at least 1 character", {"payouts": {"": "10000000"}}),
        ("should match pattern", {"payouts": {"  ": "10000000"}}),
        ("at least 1 item", {"payouts": {}}),
        ("same holder classes", {"benchmark_payouts": {"series_a": "10000000"}}),
        ("same holder classes", {"difference": {"series_a": "2800000"}}),
        (
            "Value error, payouts must sum to",
            {"payouts": {"series_a": "6800000", "common": "3199999.99"}},
        ),
        (
            "benchmark_payouts must sum to",
            {"benchmark_payouts": {"series_a": "4000000", "common": "6000000.01"}},
        ),
        ("difference for 'common'", {"difference": {"series_a": "2800000", "common": "2800000"}}),
        (
            "difference for 'common'",
            {"difference": {"series_a": "2800000", "common": "-2799999.999999"}},
        ),
        ("no more than 6 decimal places", {"exit_value": "0.0000001"}),
        ("less than or equal to 1000000000000000", {"exit_value": "1000000000000000.000001"}),
        # unbounded, this exponent takes seconds to expand
        ("less than or equal to 1000000000000000", {"exit_value": "1E+3000000"}),
        (
            "greater than or equal to -1000000000000000",
            {"difference": {"series_a": "2800000", "common": "-1000000000000001"}},
        ),
        # a JSON number may already have been rounded by the parser
        ("a string in JSON", {"exit_value": 10000000}),
        ("a string in JSON", {"exit_value": 10000000.5}),
        ("a string in JSON", {"payouts": {"series_a": 6800000, "common": "3200000"}}),
    ],
)
def test_payout_rejects(message, change):
    rejects(message, PayoutResult, PAYOUT | change)


def test_payout_rejects_floats():
    with pytest.raises(ValidationError, match="instance of Decimal"):
        PayoutResult.model_validate(PAYOUT | {"exit_value": 10000000.0})


def test_payout_checks_do_not_depend_on_decimal_precision():
    off_by_one = {"payouts": {"series_a": "6800000", "common": "3200001"}}
    moved_by_one = {"payouts": {"series_a": "6800001", "common": "3199999"}}
    with localcontext(prec=3):  # Decimal arithmetic would round both errors away
        rejects("Value error, payouts must sum to", PayoutResult, PAYOUT | off_by_one)
        rejects("difference for 'series_a'", PayoutResult, PAYOUT | moved_by_one)


def test_largest_and_smallest_money_are_accepted():
    for exit_value in ("1000000000000000", "0.000001"):
        data = {
            "exit_value": exit_value,
            "payouts": {"series_a": exit_value, "common": "0"},
            "benchmark_payouts": {"series_a": "0", "common": exit_value},
            "difference": {"series_a": exit_value, "common": f"-{exit_value}"},
        }
        result = PayoutResult.model_validate_json(json.dumps(data))
        assert PayoutResult.model_validate_json(result.model_dump_json()) == result


def test_zero_exit_is_accepted():
    zeros = {"series_a": "0", "common": "0"}
    data = {"exit_value": "0"} | dict.fromkeys(
        ("payouts", "benchmark_payouts", "difference"), zeros
    )
    assert PayoutResult.model_validate_json(json.dumps(data)).exit_value == 0


def test_card_bounds():
    for rank in (1, 10):
        assert Card.model_validate(CARD | {"rank": rank}).rank == rank
    rejects("greater than or equal to 1", Card, CARD | {"rank": 0})
    rejects("less than or equal to 10", Card, CARD | {"rank": 11})
    rejects("valid integer", Card, CARD | {"rank": "5"})
    rejects("Input should be 'pentacles', 'swords' or 'wands'", Card, CARD | {"suit": "cups"})
    rejects("Input should be 'upright' or 'reversed'", Card, CARD | {"orientation": "sideways"})


def test_fact_sheet_has_no_place_for_document_text():
    rejects("Extra inputs are not permitted", FactSheet, SHEET | {"document_text": "..."})


@pytest.mark.parametrize(
    "clause",
    [
        payload(status="missing_evidence", attributes={}),
        payload(status="conflict_detected", attributes=without("multiple"), conflicts=[conflict()]),
        payload(status="needs_review"),
    ],
    ids=lambda clause: clause["status"],
)
def test_fact_sheet_rejects_a_clause_that_is_not_ok(clause):
    ExtractedClause.model_validate_json(
        json.dumps(clause)
    )  # valid alone, so only the sheet objects
    message = f"a fact sheet needs an ok clause, not {clause['status']}"
    rejects(message, FactSheet, SHEET | {"clause": clause})


@pytest.mark.parametrize("name", ["multiple", "participating"])
def test_fact_sheet_rejects_an_ok_clause_that_cannot_be_scored(name):
    # the cap needs participation, so leave it out with either
    clause = payload(attributes=without(name, "participation_cap_multiple"))
    assert ExtractedClause.model_validate_json(json.dumps(clause)).status == "ok"
    rejects(f"a fact sheet needs a stated {name}", FactSheet, SHEET | {"clause": clause})


@pytest.mark.parametrize(
    "source",
    [
        MULTIPLE,
        {"kind": "rule", "rule_id": "LP-MULT"},
        {"kind": "benchmark", "key": "multiple"},
    ],
    ids=lambda source: source["kind"],
)
def test_claim_accepts_each_source_kind(source):
    data = CLAIM | {"source": source}
    assert json.loads(Claim.model_validate_json(json.dumps(data)).model_dump_json()) == data


@pytest.mark.parametrize(
    "message, change",
    [
        ("Input should be an object", {"source": None}),
        ("Unable to extract tag", {"source": {}}),
        ("does not match any of the expected tags", {"source": {"kind": "opinion"}}),
        ("name\n  Field required", {"source": {"kind": "attribute"}}),
        ("at least 1 character", {"source": {"kind": "attribute", "name": ""}}),
        # two sources: as a list, merged into one object, or as a second field
        (
            "Input should be an object",
            {"source": [MULTIPLE, {"kind": "rule", "rule_id": "LP-MULT"}]},
        ),
        ("Extra inputs are not permitted", {"source": MULTIPLE | {"rule_id": "LP-MULT"}}),
        ("Extra inputs are not permitted", {"rule_id": "LP-MULT"}),
        ("String should match pattern", {"text": " "}),
    ],
)
def test_claim_rejects(message, change):
    rejects(message, Claim, CLAIM | change)


@pytest.mark.parametrize(
    "figure, holder",
    [
        ("exit_value", None),
        ("payouts", "common"),
        ("benchmark_payouts", "common"),
        ("difference", "common"),
    ],
)
def test_payout_source_takes_a_holder_except_for_the_exit_value(figure, holder):
    def claim(holder):
        return CLAIM | {"source": {"kind": "payout", "figure": figure, "holder": holder}}

    assert figure in PAYOUT
    assert json.loads(Claim.model_validate(claim(holder)).model_dump_json()) == claim(holder)
    wrong = "common" if holder is None else None
    rejects("holder is required for every figure except exit_value", Claim, claim(wrong))


def test_payout_source_rejects_an_unknown_figure():
    source = {"kind": "payout", "figure": "irr", "holder": "common"}
    rejects("Input should be 'exit_value'", Claim, CLAIM | {"source": source})


@pytest.mark.parametrize("message, blank", [("at least 1 char", ""), ("match pattern", "  ")])
@pytest.mark.parametrize(
    "source, field",
    [
        (MULTIPLE, "name"),
        ({"kind": "rule"}, "rule_id"),
        ({"kind": "benchmark"}, "key"),
        ({"kind": "payout", "figure": "payouts"}, "holder"),
    ],
)
def test_claim_source_rejects_a_blank_reference(source, field, message, blank):
    rejects(message, Claim, CLAIM | {"source": source | {field: blank}})


def test_paragraph_rejects_no_claims_and_a_non_boolean_fallback():
    # an empty paragraph would pass every critic check
    rejects("at least 1 item", Paragraph, PARAGRAPH | {"claims": []})
    rejects("valid boolean", Paragraph, PARAGRAPH | {"is_fallback": "no"})


def test_checks_are_the_six_critic_checks_in_order():
    assert list(Check) == ["citation", "evidence", "number", "polarity", "card", "policy"]
    rejects("Input should be 'citation'", CheckFailure, FAILURE | {"check": "tone"})
    rejects("at least 1 character", CheckFailure, FAILURE | {"message": ""})
    rejects("should match pattern", CheckFailure, FAILURE | {"message": "  "})


@pytest.mark.parametrize("passed, failures", [(True, [FAILURE]), (False, [])])
def test_report_passes_only_without_failures(passed, failures):
    message = "a report passes if and only if it has no failures"
    rejects(message, VerifierReport, {"passed": passed, "failures": failures})


def test_report_passed_must_be_a_boolean():
    rejects("valid boolean", VerifierReport, {"passed": "yes", "failures": []})
