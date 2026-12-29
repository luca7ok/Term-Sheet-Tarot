import re
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from test_extraction_schema import ATTRIBUTES, build, conflict, without

from tarot.ontology.clauses import BENCHMARK, ClauseType
from tarot.slice.rules import Rule, RuleError, eval_condition, load_rules, score_clause

RULES_PATH = Path(__file__).parents[1] / "rules" / "liquidation_preference.yaml"
RULES = load_rules(RULES_PATH)
STANDARD = {"multiple": 1.0, "participating": False}
BASE = {"id": "BASE", "when": "true", "points": 20}


@pytest.fixture
def load(tmp_path):
    def load(*rules, **overrides):
        data = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
        path = tmp_path / "rules.yaml"
        path.write_text(yaml.safe_dump(data | {"rules": list(rules)} | overrides), encoding="utf-8")
        return load_rules(path)

    return load


def score(attributes, rules=RULES):
    return score_clause(build(attributes=attributes), rules)


def test_worked_example_scores_50():
    result = score(ATTRIBUTES)
    assert result.score == 50
    assert result.fired == (("LP-BASE", 20), ("LP-MULT", 15), ("LP-PART", 20), ("LP-CAP", -5))
    assert result.base_rule_ids == ("LP-BASE",)
    assert result.deviations == ("multiple", "participating")
    assert result.worse_than_benchmark is True
    assert result.rules_version == "0.1"


@pytest.mark.parametrize(
    "status, attributes, conflicts",
    [
        ("missing_evidence", {}, []),
        ("conflict_detected", without("multiple"), [conflict()]),
        ("needs_review", ATTRIBUTES, []),
    ],
)
def test_clause_that_is_not_ok_is_refused(status, attributes, conflicts):
    clause = build(status, attributes, conflicts=conflicts)
    with pytest.raises(RuleError, match=f"^cannot score a clause with status '{status}'$"):
        score_clause(clause, RULES)


@pytest.mark.parametrize("name", ["multiple", "participating"])
def test_null_required_attribute_is_refused(name):
    with pytest.raises(RuleError, match=f"^cannot score a clause with null {name}$"):
        score(without(name))


@pytest.mark.parametrize(
    "multiple, points", [(1.0, None), (1.01, 15), (1.5, 15), (1.51, 30), (2.0, 30)]
)
def test_multiple_boundaries(multiple, points):
    result = score(STANDARD | {"multiple": multiple})
    assert dict(result.fired).get("LP-MULT") == points
    assert result.score == 20 + (points or 0)


@pytest.mark.parametrize("cap, points, total", [(3.0, -5, 35), (3.01, None, 40), (None, None, 40)])
def test_cap_boundaries(cap, points, total):
    attributes = STANDARD | {"participating": True}
    if cap is not None:
        attributes["participation_cap_multiple"] = cap
    result = score(attributes)
    assert dict(result.fired).get("LP-CAP") == points
    assert result.score == total


def test_float_error_does_not_add_a_step(load):
    step = {"id": "STEP", "when": "multiple > 1.0", "points_per_step": 15, "step": 0.1, "over": 1.0}
    rules = load(BASE, step)
    assert score(STANDARD | {"multiple": 1.3}, rules).fired == (("BASE", 20), ("STEP", 45))
    assert score(STANDARD | {"multiple": 1.30001}, rules).fired == (("BASE", 20), ("STEP", 60))


@pytest.mark.parametrize("multiple, points", [(1.0000000001, 0), (1.000000001, 15)])
def test_steps_are_rounded_to_9_decimals(multiple, points):
    assert dict(score(STANDARD | {"multiple": multiple}).fired)["LP-MULT"] == points


@pytest.mark.parametrize(
    "points, total", [(-21, 0), (-20, 0), (-19, 1), (79, 99), (80, 100), (81, 100)]
)
def test_score_is_clamped(load, points, total):
    rules = load(BASE, {"id": "EXTRA", "when": "true == true", "points": points})
    result = score(STANDARD, rules)
    assert result.score == total
    assert result.fired == (("BASE", 20), ("EXTRA", points))


def evaluate(when, **attrs):
    return eval_condition(Rule(id="R-1", when=when), attrs)


@pytest.mark.parametrize(
    "when, value, expected",
    [
        ("true", None, True),
        ("false", None, False),
        ("True", None, True),
        ("x", True, True),
        ("not x", True, False),
        ("x == 'a'", "a", True),
        ("x == 'a'", "b", False),
        ("x == 'a'", None, False),
        ("'a' == x", "a", True),
        ("'a' == x", "b", False),
        ("x != 'a'", "b", True),
        ("x != 'a'", "a", False),
        ("x < 2", 1, True),
        ("x < 2", 2, False),
        ("x <= 2", 2, True),
        ("x <= 2", 2.01, False),
        ("x > 2", 2, False),
        ("x > 2", 2.01, True),
        ("x >= 2", 2, True),
        ("x >= 2", 1.99, False),
        ("x is None", None, True),
        ("x is None", 0, False),
        ("x is not None", None, False),
        ("x is not None", 0, True),
        ("x > 1 and x < 3", 2, True),
        ("x > 1 and x < 3", 3, False),
        ("x < 1 or x > 3", 2, False),
        ("x < 1 or x > 3", 4, True),
        ("x is not None and x > 1", None, False),
        ("x is None or x > 1", None, True),
    ],
)
def test_condition_values(when, value, expected):
    assert evaluate(when, x=value) is expected


@pytest.mark.parametrize("operator", ["<", "<=", ">", ">="])
@pytest.mark.parametrize("value", [None, "3", True])
@pytest.mark.parametrize("condition", ["x {} 2", "2 {} x"])
def test_ordering_a_value_that_is_not_a_number_names_the_rule(condition, operator, value):
    message = f"rule R-1: cannot order {value!r}, expected a number"
    with pytest.raises(RuleError, match=f"^{re.escape(message)}$"):
        evaluate(condition.format(operator), x=value)


@pytest.mark.parametrize("when", ["x", "not x", "x and true", "true and x", "x or true"])
def test_null_is_not_treated_as_false(when):
    message = "^rule R-1: expected true or false, got None$"
    with pytest.raises(RuleError, match=message):
        evaluate(when, x=None)


def test_unguarded_null_stops_scoring(load):
    cap = {"id": "CAP", "when": "participation_cap_multiple <= 3.0", "points": -5}
    with pytest.raises(RuleError, match="^rule CAP: cannot order None, expected a number$"):
        score(STANDARD, load(BASE, cap))


UNSAFE_CONDITIONS = pytest.mark.parametrize(
    "when, rejected",
    [
        ("abs(multiple) > 1", "abs(multiple)"),
        ("__import__('os')", "__import__('os')"),
        ("multiple.real > 1", "multiple.real"),
        ("multiple[0] > 1", "multiple[0]"),
        ("lambda: true", "lambda: true"),
        ("multiple + 1 > 2", "multiple + 1"),
        ("multiple > -1", "-1"),
        ("multipel > 1", "multipel"),
        ("true and multipel", "multipel"),
        ("not multipel", "multipel"),
        ("multipel is None", "multipel"),
        ("1 < multiple < 2", "1 < multiple < 2"),
        ("multiple is 1", "multiple is 1"),
        ("multiple is not 1", "multiple is not 1"),
        ("'a' in seniority", "'a' in seniority"),
        ("multiple if true else false", "multiple if true else false"),
        ("(x := true)", "(x := true)"),
        ("[multiple]", "[multiple]"),
        ("f'{multiple}'", "f'{multiple}'"),
        ("seniority == b'a'", "b'a'"),
        ("multiple == 1j", "1j"),
        ("multiple == ...", "..."),
    ],
)


def not_allowed(rejected):
    return re.escape(f"rule BAD: {rejected!r} is not allowed in a condition")


@UNSAFE_CONDITIONS
def test_unsafe_condition_is_rejected_when_the_file_loads(load, when, rejected):
    with pytest.raises(ValidationError, match=not_allowed(rejected)):
        load(BASE, {"id": "BAD", "when": when, "points": 5})


@UNSAFE_CONDITIONS
def test_unsafe_condition_is_rejected_for_a_rule_that_skipped_the_loader(when, rejected):
    with pytest.raises(RuleError, match=f"^{not_allowed(rejected)}$"):
        eval_condition(Rule(id="BAD", when=when), {"multiple": 1.0, "seniority": "a"})


@pytest.mark.parametrize("when", ["", "multiple >", "x = 1", "true; true"])
def test_condition_that_does_not_parse_is_rejected(load, when):
    with pytest.raises(ValidationError, match="rule BAD: condition does not parse"):
        load(BASE, {"id": "BAD", "when": when, "points": 5})


STEPS = {"id": "S", "when": "true", "points_per_step": 15, "step": 0.5, "over": 1.0}


@pytest.mark.parametrize(
    "rule, message",
    [
        (BASE | {"pionts": 5}, r"pionts\n  Extra inputs are not permitted"),
        ({"id": "S", "when": "true"}, r"points\n  Field required"),
        (BASE | STEPS, r"points\n  Extra inputs are not permitted"),
        ({k: v for k, v in STEPS.items() if k != "step"}, r"step\n  Field required"),
        ({k: v for k, v in STEPS.items() if k != "over"}, r"over\n  Field required"),
        (STEPS | {"step": 0}, r"step\n  Input should be greater than 0"),
        (STEPS | {"over": float("nan")}, r"over\n  Input should be a finite number"),
        (STEPS | {"over": "1.0"}, r"over\n  Input should be a valid number"),
        (STEPS | {"points_per_step": "15"}, r"points_per_step\n  Input should be a valid integer"),
        (BASE | {"points": True}, r"points\n  Input should be a valid integer"),
        (BASE | {"points": "20"}, r"points\n  Input should be a valid integer"),
        (BASE | {"id": " "}, r"id\n  String should match pattern"),
        (BASE | {"when": True}, r"when\n  Input should be a valid string"),
    ],
)
def test_malformed_rule_is_rejected(load, rule, message):
    with pytest.raises(ValidationError, match=message):
        load(BASE | {"id": "OK"}, rule)


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"extra": 1}, r"extra\n  Extra inputs are not permitted"),
        ({"clause_type": "founder_vesting"}, r"clause_type\n  Input should be"),
        ({"version": ""}, r"version\n  String should have at least 1 character"),
        ({"version": 0.1}, r"version\n  Input should be a valid string"),
        ({"benchmark": {"multipel": 1.0}}, r"multipel\n  Extra inputs are not permitted"),
        ({"benchmark": {"multiple": "1x"}}, r"multiple\n  Input should be a valid number"),
        ({"rules": []}, "one rule must have the condition 'true'"),
        ({"rules": [BASE | {"when": "multiple > 1"}]}, "one rule must have the condition 'true'"),
        ({"rules": [BASE, BASE | {"points": 1}]}, "rule ids must not repeat"),
    ],
)
def test_malformed_file_is_rejected(load, overrides, message):
    with pytest.raises(ValidationError, match=message):
        load(BASE, **overrides)


def test_benchmark_matches_the_ontology():
    expected = BENCHMARK[ClauseType.liquidation_preference].model_dump(
        include={"multiple", "participating"}
    )
    assert RULES.benchmark.model_dump(exclude_none=True) == expected


@pytest.mark.parametrize(
    "change, total, deviations, worse",
    [
        ({}, 20, (), False),
        ({"multiple": 0.5}, 20, ("multiple",), False),
        ({"multiple": 1.01}, 35, ("multiple",), True),
        ({"participating": True}, 40, ("participating",), True),
        ({"dividends_included": "cumulative"}, 30, (), True),
        ({"dividends_included": "declared_unpaid_only"}, 20, (), False),
        ({"seniority": "senior_to_prior_preferred"}, 25, (), True),
        ({"seniority": "senior_to_common"}, 20, (), False),
    ],
)
def test_deviations_and_worse_than_benchmark(change, total, deviations, worse):
    result = score(STANDARD | change)
    assert result.score == total
    assert result.deviations == deviations
    assert result.worse_than_benchmark is worse


@pytest.mark.parametrize("points, worse", [(-1, False), (0, False), (1, True)])
def test_only_positive_non_base_points_are_worse(load, points, worse):
    extra = {"id": "EXTRA", "when": "participating == false", "points": points}
    result = score(STANDARD, load(BASE, extra))
    assert result.fired == (("BASE", 20), ("EXTRA", points))
    assert result.worse_than_benchmark is worse


def test_base_rule_ids_come_from_the_file(load):
    extra = {"id": "EXTRA", "when": "participating == false", "points": 5}
    result = score(STANDARD, load(BASE | {"id": "B1"}, extra, BASE | {"id": "B2"}))
    assert result.base_rule_ids == ("B1", "B2")
    assert result.worse_than_benchmark is True


@pytest.mark.parametrize(
    "when, message",
    [
        ("dividends_included == 'cumulativ'", "cannot compare dividends_included == 'cumulativ'"),
        ("'junior' != seniority", "cannot compare 'junior' != seniority"),
        ("seniority > 'senior_to_common'", "cannot compare seniority > 'senior_to_common'"),
        ("seniority == dividends_included", "cannot compare seniority == dividends_included"),
        ("multiple > 'a'", "cannot compare multiple > 'a'"),
        ("multiple > None", "cannot compare multiple > None"),
        ("multiple == true", "cannot compare multiple == true"),
        ("None == None", "cannot compare None == None"),
        ("participating < 2", "cannot compare participating < 2"),
        ("participating < true", "cannot compare participating < true"),
        ("(multiple > 'a') is None", "cannot compare multiple > 'a'"),
        ("multiple", "multiple is not true or false"),
        ("1.0", "1.0 is not true or false"),
        ("not multiple", "multiple is not true or false"),
        ("participating and seniority", "seniority is not true or false"),
        ("participating or multiple > 'a'", "cannot compare multiple > 'a'"),
    ],
)
def test_condition_with_wrong_types_is_rejected_when_the_file_loads(load, when, message):
    with pytest.raises(ValidationError, match=re.escape(f"rule BAD: {message} [")):
        load(BASE, {"id": "BAD", "when": when, "points": 5})


@pytest.mark.parametrize(
    "when",
    [
        "multiple > 1",
        "1.5 <= multiple",
        "multiple == participation_cap_multiple",
        "'senior_to_common' == seniority",
        "dividends_included != 'none'",
        "participating",
        "not participating or false",
        "(multiple is None) == false",
    ],
)
def test_condition_with_matching_types_loads(load, when):
    assert load(BASE, {"id": "OK", "when": when, "points": 5}).rules[1].when == when


def test_stepped_rule_never_subtracts_below_its_threshold(load):
    rules = load(BASE, STEPS | {"when": "participating == false", "over": 5.0})
    assert score(STANDARD, rules).fired == (("BASE", 20), ("S", 0))


def test_multiple_too_large_to_score_names_the_rule():
    with pytest.raises(RuleError, match=r"^rule LP-MULT: multiple 1e\+308 is too large to score$"):
        score(STANDARD | {"multiple": 1e308})
