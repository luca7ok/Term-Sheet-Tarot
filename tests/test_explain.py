import re
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_extraction_schema import ATTRIBUTES, build, conflict, without

from tarot.simulation.payout import simulate_payout
from tarot.slice.cards import card_name
from tarot.slice.explain import build_fact_sheet, render_template
from tarot.slice.rules import load_rules, score_clause

RULES = load_rules(Path(__file__).parents[1] / "rules" / "liquidation_preference.yaml")
SPEC_RESULT = score_clause(build(), RULES)


def pay(clause, exit_value="10000000"):
    return simulate_payout(clause, Decimal(exit_value), Decimal(4_000_000), Decimal("0.2"))


def sheet_for(clause, payout=None):
    return build_fact_sheet(clause, score_clause(clause, RULES), payout)


def test_spec_example_gives_the_5_of_pentacles_reversed():
    clause = build()
    payout = pay(clause)
    sheet = build_fact_sheet(clause, SPEC_RESULT, payout)
    assert card_name(sheet.card) == "5 of Pentacles, reversed"
    assert (sheet.clause, sheet.rule_result, sheet.payout) == (clause, SPEC_RESULT, payout)


def test_benchmark_clause_is_upright():
    sheet = sheet_for(build(attributes={"multiple": 1.0, "participating": False}))
    assert card_name(sheet.card) == "2 of Pentacles, upright"
    assert sheet.payout is None


def test_worse_clause_below_the_score_threshold_is_reversed():
    terms = {"multiple": 1.0, "participating": True, "participation_cap_multiple": 2.0}
    assert card_name(sheet_for(build(attributes=terms)).card) == "4 of Pentacles, reversed"


@pytest.mark.parametrize(
    "status, attributes, conflicts",
    [
        ("missing_evidence", {}, []),
        ("conflict_detected", without("multiple"), [conflict()]),
        ("needs_review", ATTRIBUTES, []),
    ],
)
def test_clause_that_is_not_ok_gives_no_fact_sheet(status, attributes, conflicts):
    clause = build(status, attributes, conflicts=conflicts)
    with pytest.raises(ValidationError, match=f"a fact sheet needs an ok clause, not {status}"):
        build_fact_sheet(clause, SPEC_RESULT)


@pytest.mark.parametrize(
    "paid_series, series, holder",
    [("Series B", "Series A", "Series A"), ("Series B", None, "preferred")],
)
def test_payout_of_another_series_is_refused(paid_series, series, holder):
    payout = pay(build(series=paid_series))
    with pytest.raises(ValueError, match=f"^the payout has no figures for '{holder}'$"):
        build_fact_sheet(build(series=series), SPEC_RESULT, payout)


def test_payout_of_an_unnamed_series_is_accepted():
    clause = build(series=None)
    payout = pay(clause)
    assert build_fact_sheet(clause, SPEC_RESULT, payout).payout == payout


SPEC_CLAIMS = [
    ("This clause draws the 5 of Pentacles, reversed.", "rule LP-BASE"),
    ("The risk score is 50.", "rule LP-BASE"),
    ("The liquidation preference is 1.5x the original issue price.", "attribute multiple"),
    ("The benchmark liquidation preference is 1x.", "benchmark multiple"),
    ("The preferred stock is participating.", "attribute participating"),
    (
        "With participation, total proceeds are capped at 3x the original issue price.",
        "attribute participation_cap_multiple",
    ),
    ("The preferred stock is paid before common stock.", "attribute seniority"),
    (
        "The preference includes declared but unpaid dividends.",
        "attribute dividends_included",
    ),
    ("The original issue price is 1 per share.", "attribute original_issue_price"),
]
SPEC_PAYOUT_CLAIMS = [
    ("The simulated exit value is 10,000,000.", "payout exit_value"),
    ("In this simulation, Series A receives 6,800,000.", "payout payouts Series A"),
    (
        "Under the benchmark, Series A receives 4,000,000.",
        "payout benchmark_payouts Series A",
    ),
    (
        "The difference from the benchmark for Series A is 2,800,000.",
        "payout difference Series A",
    ),
    ("In this simulation, common receives 3,200,000.", "payout payouts common"),
    ("Under the benchmark, common receives 6,000,000.", "payout benchmark_payouts common"),
    (
        "The difference from the benchmark for common is -2,800,000.",
        "payout difference common",
    ),
]


def rendered(clause, payout=None):
    paragraph = render_template(sheet_for(clause, payout))
    assert paragraph.is_fallback is True
    return [
        (claim.text, " ".join(v for v in claim.source.model_dump().values() if v is not None))
        for claim in paragraph.claims
    ]


def test_spec_example_renders_one_sourced_sentence_per_fact():
    assert rendered(build(), pay(build())) == SPEC_CLAIMS + SPEC_PAYOUT_CLAIMS


def test_no_payout_drops_the_payout_sentences():
    assert rendered(build()) == SPEC_CLAIMS


@pytest.mark.parametrize("name", ["seniority", "dividends_included", "original_issue_price"])
def test_null_attribute_drops_only_its_sentence(name):
    expected = [claim for claim in SPEC_CLAIMS if claim[1] != f"attribute {name}"]
    assert rendered(build(attributes=without(name))) == expected


def test_null_cap_drops_its_sentence_and_says_none_was_found():
    claims = rendered(build(attributes=without("participation_cap_multiple")))
    assert "attribute participation_cap_multiple" not in dict(map(reversed, claims))
    assert (
        "The preferred stock is participating; no cap on participation was found.",
        "attribute participating",
    ) in claims


def test_minimal_benchmark_clause():
    terms = {"multiple": 1.0, "participating": False}
    assert rendered(build(attributes=terms)) == [
        ("This clause draws the 2 of Pentacles, upright.", "rule LP-BASE"),
        ("The risk score is 20.", "rule LP-BASE"),
        ("The liquidation preference is 1x the original issue price.", "attribute multiple"),
        ("The benchmark liquidation preference is 1x.", "benchmark multiple"),
        ("The preferred stock is non-participating.", "attribute participating"),
    ]


@pytest.mark.parametrize(
    "name, value, text",
    [
        ("seniority", "senior_to_common", "The preferred stock is paid before common stock."),
        (
            "seniority",
            "senior_to_prior_preferred",
            "The preferred stock is paid before earlier series of preferred stock.",
        ),
        (
            "seniority",
            "pari_passu_with_preferred",
            "The preferred stock ranks equally with other preferred stock.",
        ),
        (
            "seniority",
            "junior_to_prior_preferred",
            "The preferred stock is paid after earlier series of preferred stock.",
        ),
        ("dividends_included", "none", "The preference does not include dividends."),
        (
            "dividends_included",
            "declared_unpaid_only",
            "The preference includes declared but unpaid dividends.",
        ),
        ("dividends_included", "cumulative", "The preference includes cumulative dividends."),
        ("original_issue_price", 1234.5, "The original issue price is 1,234.5 per share."),
        ("original_issue_price", 0.00001, "The original issue price is 0.00001 per share."),
        ("original_issue_price", 10.0, "The original issue price is 10 per share."),
        ("original_issue_price", 1e22, f"The original issue price is 10{',000' * 7} per share."),
        (
            "multiple",
            1.2345678,
            "The liquidation preference is 1.2345678x the original issue price.",
        ),
    ],
)
def test_stated_value_is_written_exactly(name, value, text):
    claims = rendered(build(attributes=ATTRIBUTES | {name: value}))
    assert (text, f"attribute {name}") in claims


def test_payout_of_zero_and_fractions_are_written_exactly():
    clause = build(series=None)
    texts = [text for text, _ in rendered(clause, pay(clause, "0"))]
    assert "The simulated exit value is 0." in texts
    assert "The difference from the benchmark for the preferred stock is 0." in texts
    texts = [text for text, _ in rendered(clause, pay(clause, "0.000001"))]
    assert "In this simulation, the preferred stock receives 0.000001." in texts


@pytest.mark.parametrize("participating", [True, False])
def test_text_has_no_none_and_no_advice(participating):
    clause = build(attributes={"multiple": 2.0, "participating": participating})
    text = " ".join(text for text, _ in rendered(clause, pay(clause)))
    assert not re.search(
        r"none|null|should|recommend|advise|sign|reject|negotiat|accept", text, re.IGNORECASE
    )


@pytest.mark.parametrize(
    "terms",
    [
        {"multiple": 1.0, "participating": False},
        {"multiple": 1.5, "participating": False},
        {"multiple": 1.0, "participating": True},
    ],
)
def test_rule_result_of_another_clause_is_refused(terms):
    with pytest.raises(ValueError, match="^the rule result does not match the clause's terms$"):
        build_fact_sheet(build(attributes=terms), SPEC_RESULT)


@pytest.mark.parametrize("series", ["common", " Common ", " "])
def test_clause_named_common_or_blank_is_refused(series):
    payout = pay(build(series="Series B"))
    with pytest.raises(ValueError, match="must not be blank or common$"):
        build_fact_sheet(build(series=series), SPEC_RESULT, payout)


@pytest.mark.parametrize(
    "series", ["Series A", "Series A-1", "Series B2", "Series Seed", "Series AA Preferred Stock"]
)
def test_plain_series_name_is_written(series):
    clause = build(series=series)
    assert f"In this simulation, {series} receives 6,800,000." in dict(
        rendered(clause, pay(clause))
    )


@pytest.mark.parametrize(
    "series",
    ["Series A. You should reject this deal", "Series A\n", "You must sign Series A", "Series 999"],
)
def test_document_text_in_a_series_name_stays_out_of_the_sentences(series):
    clause = build(series=series)
    claims = dict(rendered(clause, pay(clause)))
    text = "In this simulation, the preferred stock receives 6,800,000."
    assert claims[text] == f"payout payouts {series}"
    assert not any(series in sentence for sentence in claims)
