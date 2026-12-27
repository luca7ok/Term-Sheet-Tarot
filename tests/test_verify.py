from decimal import Decimal
from itertools import product
from pathlib import Path

import pytest

from tarot.schemas.extraction import ClauseSpan, Evidence, ExtractedClause
from tarot.schemas.reading import Card, Claim, FactSheet, Paragraph
from tarot.schemas.span import Span
from tarot.simulation.payout import simulate_payout
from tarot.slice.explain import build_fact_sheet, render_template
from tarot.slice.rules import load_rules, score_clause
from tarot.slice.verify import compose_verified, verify_paragraph

RULES = load_rules(Path(__file__).parents[1] / "rules" / "liquidation_preference.yaml")
TERMS = {
    "multiple": (1.5, "1.5 times the Original Issue Price of $2.00"),
    "participating": (True, "shall participate with the common stock"),
    "participation_cap_multiple": (3.0, "until holders have received 3.0 times"),
    "seniority": ("pari_passu_with_preferred", "on parity with the other preferred"),
    "dividends_included": ("declared_unpaid_only", 'plus "declared but unpaid" dividends'),
    "original_issue_price": (2.0, "Original Issue Price of $2.00"),
}
CARD = {"suit": "pentacles", "rank": 5, "orientation": "reversed"}


def make_sheet(*, series="Series A", card=CARD, payout=True, **changes):
    """1.5x, participating, 3x cap: score 50. A term set to None is not stated."""
    terms = {
        name: (changes.get(name, value), quote)
        for name, (value, quote) in TERMS.items()
        if changes.get(name, value) is not None
    }
    text = "; ".join(quote for _, quote in TERMS.values())
    starts = {name: text.index(quote) for name, (_, quote) in terms.items()}
    clause = ExtractedClause(
        document_id="doc",
        clause_id="lp",
        series=series,
        status="ok",
        spans=(ClauseSpan(start=0, end=len(text), chunk_id="c1"),),
        attributes={name: value for name, (value, _) in terms.items()},
        evidence={
            name: Evidence(quote=q, span=Span(start=starts[name], end=starts[name] + len(q)))
            for name, (_, q) in terms.items()
        },
    )
    deal = (Decimal("10000000"), Decimal("4000000"), Decimal("0.2"))
    return FactSheet(
        clause=clause,
        rule_result=score_clause(clause, RULES),
        card=Card.model_validate(card),
        payout=simulate_payout(clause, *deal) if payout else None,
    )


SHEET = make_sheet()
DOCUMENT = "; ".join(quote for _, quote in TERMS.values())


def attribute(name):
    return {"kind": "attribute", "name": name}


def rule(rule_id):
    return {"kind": "rule", "rule_id": rule_id}


def benchmark(key):
    return {"kind": "benchmark", "key": key}


def payout(figure, holder=None):
    return {"kind": "payout", "figure": figure, "holder": holder}


def verify(*claims, sheet=SHEET, document=DOCUMENT, policy=lambda text: None):
    paragraph = Paragraph(
        claims=tuple(Claim(text=text, source=source) for text, source in claims),
        is_fallback=False,
    )
    return verify_paragraph(paragraph, sheet, document, policy)


def checks(*claims, **kwargs):
    report = verify(*claims, **kwargs)
    assert report.passed == (not report.failures)
    return [failure.check.value for failure in report.failures]


MULTIPLE = ("The multiple is 1.5x.", attribute("multiple"))


def test_a_missing_policy_function_raises_instead_of_passing():
    with pytest.raises(ValueError, match="^a policy function is required"):
        verify(MULTIPLE, policy=None)


@pytest.mark.parametrize(
    "claim",
    [
        MULTIPLE,
        ("The clause scores 50.", rule("LP-MULT")),
        ("The benchmark multiple is 1x.", benchmark("multiple")),
        ("The exit value is $10,000,000.", payout("exit_value")),
        ("Series A receives $6,800,000.", payout("payouts", "Series A")),
        ("Under the benchmark, common receives $6,000,000.", payout("benchmark_payouts", "common")),
        ("Common receives $2,800,000 less.", payout("difference", "common")),
    ],
)
def test_a_true_claim_passes_for_every_source_kind(claim):
    assert verify(claim).passed


@pytest.mark.parametrize(
    "text, source, named",
    [
        ("The multiple is 1.5x.", attribute("multiplier"), "attribute 'multiplier'"),
        ("The rule adds 20 points.", rule("LP-FAKE"), "rule 'LP-FAKE'"),
        ("The rule adds 10 points.", rule("LP-DIV"), "rule 'LP-DIV'"),
        ("The benchmark multiple is 1x.", benchmark("multiples"), "benchmark 'multiples'"),
        ("The benchmark has no cap.", benchmark("cap"), "benchmark 'cap'"),
        ("The benchmark is pari passu.", benchmark("seniority"), "benchmark 'seniority'"),
        ("Series A receives $6,800,000.", payout("payouts", "series_a"), "payouts for 'series_a'"),
        ("Series A receives $6,800,000.", payout("payouts", "preferred"), "payouts for 'pref"),
    ],
)
def test_a_citation_that_is_not_in_the_fact_sheet_fails(text, source, named):
    [failure] = verify((text, source)).failures
    assert failure.check == "citation"
    assert named in failure.message
    assert text in failure.message


def test_an_attribute_the_document_does_not_state_cannot_be_cited():
    sheet = make_sheet(participation_cap_multiple=None)
    claim = ("The holder may take 3x.", attribute("participation_cap_multiple"))
    assert checks(claim, sheet=sheet) == ["citation"]
    assert checks(claim) == []


@pytest.mark.parametrize("source", [payout("exit_value"), payout("payouts", "common")])
def test_a_payout_claim_fails_when_no_payout_was_simulated(source):
    sheet = make_sheet(payout=False)
    [failure] = verify(("Common receives $3,200,000.", source), sheet=sheet).failures
    assert failure.check == "citation"
    assert "no payout" in failure.message


def test_the_holder_key_is_preferred_when_the_series_is_not_stated():
    sheet = make_sheet(series=None)
    text = "The preferred receives $6,800,000."
    assert checks((text, payout("payouts", "preferred")), sheet=sheet) == []
    assert checks((text, payout("payouts", "Series A")), sheet=sheet) == ["citation"]


@pytest.mark.parametrize(
    "written",
    [
        "1.5x",
        "1.5",
        "1.50 times",
        "one and a half times",
        "one and one half times",
        "one point five times",
        "150%",
        "150 percent",
        "１.５x",
    ],
)
def test_the_same_number_matches_however_it_is_written(written):
    assert checks((f"The multiple is {written}.", attribute("multiple"))) == []


@pytest.mark.parametrize(
    "written",
    [
        "$2,800,000",
        "$2.8 million",
        "$2.8m",
        "2.8mm",
        "2,800 thousand",
        "2800k",
        "0.0028bn",
        "0.0028 billion",
    ],
)
def test_money_matches_in_any_scale(written):
    claim = f"Series A receives {written} more."
    assert checks((claim, payout("difference", "Series A"))) == []


@pytest.mark.parametrize(
    "extra",
    [
        "2",
        "2.0x",
        "two times",
        "Two-times",
        "twice",
        "double",
        "doubled",
        "tripled",
        "twofold",
        "two hundred",
        "twenty-five",
        "fifteen",
        "half",
        "a third",
        "zero",
        "a dozen",
        "a million",
        "½",
        "tw\u200bo",
        "1.5 million",
        "1.5%",
        "-1.5",
        "minus 1.5",
        "1.5.2",
        "1,5",
        "1.5e3",
        "9" * 400,
    ],
)
def test_a_number_the_cited_source_does_not_hold_fails(extra):
    text = f"The multiple is 1.5x and {extra}."
    failures = verify((text, attribute("multiple"))).failures
    assert {failure.check for failure in failures} == {"number"}


@pytest.mark.parametrize(
    "text, source, wrong",
    [
        ("The multiple is 1.5x with a 3x cap.", attribute("multiple"), "3x"),
        ("The holder is participating up to 3x.", attribute("participating"), "3x"),
        ("The multiple of 1.5x scores 50.", attribute("multiple"), "50"),
        ("The benchmark multiple is 1x, not 1.5x.", benchmark("multiple"), "1.5x"),
        ("The benchmark is non-participating at 1x.", benchmark("participating"), "1x"),
        ("This adds 15 points to a 3x cap.", rule("LP-MULT"), "3x"),
        ("This adds 20 points to 1.5x.", rule("LP-PART"), "1.5x"),
        ("This rule adds 20 points, not 15.", rule("LP-BASE"), "15"),
        ("The exit is $10 million; common gets $3.2 million.", payout("exit_value"), "3.2 million"),
        ("Common receives $3.2 million, not $6 million.", payout("payouts", "common"), "6 million"),
    ],
)
def test_a_number_from_another_source_fails_and_is_named(text, source, wrong):
    failures = [f for f in verify((text, source)).failures if f.check == "number"]
    assert len(failures) == 1
    assert f"number '{wrong}'" in failures[0].message


def test_a_rule_claim_may_use_points_score_rank_and_the_attributes_the_rule_reads():
    text = "A multiple of 1.5x adds 15 points; the score is 50 and the card is the 5 of Pentacles."
    assert checks((text, rule("LP-MULT"))) == []
    assert checks(("The 3x cap subtracts 5 points.", rule("LP-CAP"))) == []


@pytest.mark.parametrize("each", RULES.rules, ids=lambda each: each.id)
def test_the_attributes_a_rule_may_mention_are_the_ones_its_condition_reads(each):
    sheet = make_sheet(
        multiple=7.25,
        participation_cap_multiple=2.75,
        dividends_included="cumulative",
        seniority="senior_to_prior_preferred",
        payout=False,
    )
    for name, value in (("multiple", 7.25), ("participation_cap_multiple", 2.75)):
        found = checks((f"The term is {value}x.", rule(each.id)), sheet=sheet)
        reads = name in each.when.replace(".", " ").split()
        assert found == ([] if reads else ["number"])


@pytest.mark.parametrize("figure", ["-$2,800,000", "$-2,800,000", "−2,800,000", "minus 2,800,000"])
def test_a_signed_number_must_have_the_right_sign(figure):
    text = f"The difference is {figure} for {{}}."
    assert checks((text.format("common"), payout("difference", "common"))) == []
    assert checks((text.format("Series A"), payout("difference", "Series A"))) == ["number"]


def test_a_series_name_with_a_number_is_not_a_figure():
    sheet = make_sheet(series="Series A-1")
    assert checks(("Series A-1 has a 1.5x multiple.", attribute("multiple")), sheet=sheet) == []


def test_a_series_name_that_is_only_a_number_does_not_hide_that_number():
    sheet = make_sheet(series="7x")
    claim = ("The multiple is 1.5x, or 7x.", attribute("multiple"))
    assert checks(claim, sheet=sheet) == ["number"]


@pytest.mark.parametrize("word", ["someone", "tenant", "The holder is paid first and"])
def test_words_that_only_contain_a_number_word_are_not_numbers(word):
    assert checks((f"{word} has a multiple of 1.5x.", attribute("multiple"))) == []


def test_a_verbatim_quote_of_the_cited_evidence_passes():
    for quoted in (
        '"1.5 times the Original Issue Price of $2.00"',
        "“1.5 times the Original Issue Price of $2.00”",
        "'1.5 times the Original Issue Price of $2.00.'",
        '"1.5 times the Original Issue Price,"',
    ):
        text = f"The multiple is 1.5x: the document says {quoted}"
        assert checks((text, attribute("multiple"))) == []
    text = 'It includes "plus "declared but unpaid" dividends", so declared but unpaid dividends.'
    assert checks((text, attribute("dividends_included"))) == []


@pytest.mark.parametrize(
    "quoted",
    [
        '"1.5 times the original issue price"',
        "“1.5 times our Original Issue Price”",
        "'1.5 times the purchase price'",
        "‘1.5 times the purchase price’",
        '"shall participate with the common stock"',
        '"1.5 times the Original Issue Price',
        '""',
        '" "',
    ],
)
def test_an_altered_foreign_or_unclosed_quote_fails(quoted):
    text = f"The multiple is 1.5x: the document says {quoted}"
    assert checks((text, attribute("multiple"))) == ["evidence"]


def test_a_figure_cannot_hide_in_part_of_a_quote():
    text = 'The multiple is 1.5x and the price is "$2.00".'
    assert checks((text, attribute("multiple"))) == ["number"]
    whole = 'The multiple is "1.5 times the Original Issue Price of $2.00".'
    assert checks((whole, attribute("multiple"))) == ["evidence"]


def test_apostrophes_are_not_quotes_and_names_may_be_quoted():
    text = "The holders' multiple isn't below the founders' 1.5x for \"Series A\"."
    assert checks((text, attribute("multiple"))) == []


@pytest.mark.parametrize("source", [attribute("multiple"), rule("LP-MULT")])
def test_evidence_that_is_not_verbatim_in_the_document_fails(source):
    altered = DOCUMENT.replace("1.5 times", "2.5 times")
    [failure] = verify(("The multiple is 1.5x.", source), document=altered).failures
    assert failure.check == "evidence"
    assert "quote for 'multiple' is not in the document" in failure.message
    assert checks(("The rule adds 20 points.", rule("LP-PART")), document=altered) == []


@pytest.mark.parametrize(
    "text, source",
    [
        ("The multiple is generous.", attribute("multiple")),
        ("The benchmark multiple is low.", benchmark("multiple")),
        ("The exit value is large.", payout("exit_value")),
        ("Common receives little.", payout("payouts", "common")),
    ],
)
def test_a_claim_must_state_the_figure_it_cites(text, source):
    [failure] = verify((text, source)).failures
    assert failure.check == "evidence"
    assert "does not state" in failure.message


@pytest.mark.parametrize(
    "text, source",
    [
        ("Common receives $6,800,000.", payout("payouts", "Series A")),
        ("Series A and common receive $6,800,000.", payout("payouts", "Series A")),
        ("Series B receives $6,800,000.", payout("payouts", "Series A")),
        ("The investor receives $6,800,000.", payout("payouts", "Series A")),
        ("Series B has a 1.5x multiple.", attribute("multiple")),
        ("Series A-1 has a 1.5x multiple.", attribute("multiple")),
        ("Series Seed has a 1.5x multiple.", attribute("multiple")),
        ("Under the benchmark, common receives $3,200,000.", payout("payouts", "common")),
        ("Common receives $6,000,000.", payout("benchmark_payouts", "common")),
        ("The multiple is 1x.", benchmark("multiple")),
        ("The benchmark multiple is 1.5x.", attribute("multiple")),
        ("LP-SEN adds 15 points.", rule("LP-MULT")),
        ("LP-FAKE adds 15 points.", rule("LP-MULT")),
    ],
)
def test_a_true_figure_given_to_the_wrong_subject_fails(text, source):
    assert "evidence" in checks((text, source))


def test_names_match_in_any_case_and_a_rule_may_name_itself():
    assert checks(("SERIES A receives $6,800,000.", payout("payouts", "Series A"))) == []
    assert checks(("LP-MULT adds 15 points.", rule("LP-MULT"))) == []
    sheet = make_sheet(series="Series A Preferred Stock")
    assert checks(("Series A has a 1.5x multiple.", attribute("multiple")), sheet=sheet) == []


STATED = {
    "participating": (
        [
            "is participating",
            "participates with common",
            "is fully participating",
            "is a double-dip",
            "is not non-participating",
        ],
        [
            "is non-participating",
            "is nonparticipating",
            "is NON-PARTICIPATING",
            "is non‑participating",
            "is not participating",
            "is not a participating preferred",
            "does not participate",
            "doesn’t participate",
            "never participates",
            "cannot participate",
            "has no participation right",
            "comes without participation",
            "is a single-dip",
        ],
    ),
}
UNCAPPED = {"participation_cap_multiple": None}


@pytest.mark.parametrize("participating", [True, False])
def test_participation_wording_must_match_the_attribute(participating):
    sheet = make_sheet(participating=participating, **UNCAPPED)
    source = attribute("participating")
    for value, phrases in zip((True, False), STATED["participating"], strict=True):
        for phrase in phrases:
            found = checks((f"The holder {phrase}.", source), sheet=sheet)
            assert found == ([] if value is participating else ["polarity"]), phrase


CAP_STATED = ["Participation is capped", "There is a cap on participation"]
CAP_DENIED = [
    "Participation is uncapped",
    "Participation is not capped",
    "There is no cap",
    "There is no participation cap",
    "The holder participates without a cap",
    "The holder has unlimited participation",
]
CAP_NOT_FOUND = [
    "No cap was found",
    "No cap on participation was found",
    "No participation cap is stated",
    "A cap was not found",
]


@pytest.mark.parametrize(
    "cap, true, false",
    [
        (3.0, CAP_STATED, CAP_DENIED + CAP_NOT_FOUND),
        (None, CAP_NOT_FOUND, CAP_STATED + CAP_DENIED),
    ],
)
def test_a_cap_is_never_denied_only_reported_as_not_found(cap, true, false):
    sheet = make_sheet(participation_cap_multiple=cap)
    for text in true + false:
        found = checks((f"{text}.", attribute("participating")), sheet=sheet)
        assert found == (["polarity"] if text in false else []), text


SENIORITY = {
    "senior_to_common": ["is senior to the common stock"],
    "senior_to_prior_preferred": [
        "is senior to the prior preferred",
        "ranks ahead of all other preferred stock",
    ],
    "pari_passu_with_preferred": ["ranks pari passu", "ranks equally", "is on parity"],
    "junior_to_prior_preferred": ["is junior to the prior preferred", "is subordinate to it"],
}


@pytest.mark.parametrize("seniority", SENIORITY)
def test_seniority_wording_must_match_the_attribute(seniority):
    sheet = make_sheet(seniority=seniority, payout=False)
    for value, phrases in SENIORITY.items():
        for phrase in phrases:
            found = checks((f"The series {phrase}.", attribute("seniority")), sheet=sheet)
            assert found == ([] if value == seniority else ["polarity"]), phrase


def test_a_denied_seniority_fails_whatever_the_attribute_says():
    for phrase in ("is not senior to common", "isn't pari passu", "is not junior to it"):
        assert checks((f"The series {phrase}.", attribute("seniority"))) == ["polarity"]


DIVIDENDS = {
    "none": ["No dividends are included", "It excludes dividends"],
    "declared_unpaid_only": ["Declared but unpaid dividends are included"],
    "cumulative": ["Dividends are cumulative"],
}


@pytest.mark.parametrize("dividends", DIVIDENDS)
def test_dividend_wording_must_match_the_attribute(dividends):
    sheet = make_sheet(dividends_included=dividends, payout=False)
    source = attribute("dividends_included")
    for value, texts in DIVIDENDS.items():
        for text in texts:
            found = checks((f"{text}.", source), sheet=sheet)
            assert found == ([] if value == dividends else ["polarity"]), text
    for text in ("Dividends are non-cumulative.", "Dividends are not cumulative."):
        assert checks((text, source), sheet=sheet) == (
            ["polarity"] if dividends == "cumulative" else []
        )


@pytest.mark.parametrize(
    "text", ["Participation is capped", "Dividends are non-cumulative", "It ranks pari passu"]
)
def test_wording_about_a_term_the_document_does_not_state_fails(text):
    sheet = make_sheet(participation_cap_multiple=None, dividends_included=None, seniority=None)
    assert checks((f"LP-BASE: {text}.", rule("LP-BASE")), sheet=sheet) == ["polarity"]


def test_every_claim_is_checked_for_polarity_whatever_it_cites():
    claims = [
        ("The multiple is 1.5x and non-participating.", attribute("multiple")),
        ("This non-participating term adds 20 points.", rule("LP-PART")),
        ("Common receives $3,200,000, as this is non-participating.", payout("payouts", "common")),
    ]
    assert checks(*claims) == ["polarity"] * 3


def test_a_benchmark_claim_is_compared_with_the_benchmark_terms():
    source = benchmark("participating")
    assert checks(("The benchmark is non-participating.", source)) == []
    assert checks(("The benchmark is participating.", source)) == ["polarity"]


@pytest.mark.parametrize("name", ["participating", "seniority", "dividends_included"])
def test_a_claim_must_state_the_wording_of_the_term_it_cites(name):
    assert checks(("This term is generous.", attribute(name))) == ["evidence"]


def test_the_direction_of_a_payout_difference_must_match_its_sign():
    for holder, true, false in (("Series A", "more", "less"), ("common", "less", "more")):
        text = f"The {holder} holders receive $2,800,000 {{}} than under the benchmark."
        source = payout("difference", holder)
        assert checks((text.format(true), source)) == []
        assert checks((text.format(false), source)) == ["polarity"]


def test_the_direction_of_rule_points_must_match_their_sign():
    assert checks(("This raises the risk score.", rule("LP-MULT"))) == []
    assert checks(("This subtracts 15 points.", rule("LP-MULT"))) == ["polarity"]
    assert checks(("This lowers the score by 5 points.", rule("LP-CAP"))) == []
    assert checks(("This adds 5 points.", rule("LP-CAP"))) == ["polarity"]


def test_a_comparison_with_the_benchmark_must_match_the_rule_result():
    worse = ("The terms are worse than the benchmark.", rule("LP-BASE"))
    fine = ("The terms are no worse than the benchmark.", rule("LP-BASE"))
    better = ("The terms are better than the benchmark.", rule("LP-BASE"))
    level = ("The terms are in line with the benchmark.", rule("LP-BASE"))
    plain = make_sheet(
        multiple=1.0,
        participating=False,
        participation_cap_multiple=None,
    )
    assert checks(worse, fine, better, level) == ["polarity"] * 3
    assert checks(worse, fine, level, sheet=plain) == ["polarity"]
    assert checks(better, sheet=plain) == ["polarity"]


@pytest.mark.parametrize(
    "text",
    [
        "The card is the 5 of Pentacles, reversed.",
        "The card is the Five of Pentacles (reversed).",
        "The card has rank 5 in the suit of Pentacles.",
        "The reversed card is five of pentacles.",
        "The card is inverted.",
    ],
)
def test_the_drawn_card_passes_however_it_is_written(text):
    assert checks((text, rule("LP-BASE"))) == []


@pytest.mark.parametrize(
    "text, named",
    [
        ("The card is the 5 of Swords.", "Swords"),
        ("The card is the 5 of Wands.", "Wands"),
        ("The card is the 5 of Cups.", "Cups"),
        ("The suit is coins.", "coins"),
        ("The card is the 50 of Pentacles.", "50"),
        ("The card has rank 20.", "20"),
        ("The card is the Queen of Pentacles.", "Queen"),
        ("The card is The Tower.", "Tower"),
        ("The 5 of Pentacles is upright.", "upright"),
        ("The 5 of Pentacles is not reversed.", "not reversed"),
    ],
)
def test_a_wrong_card_or_orientation_fails(text, named):
    [failure] = verify((text, rule("LP-BASE"))).failures
    assert failure.check == "card"
    assert named in failure.message


def test_a_wrong_card_rank_is_a_card_failure():
    assert checks(("The card is the 6 of Pentacles.", rule("LP-BASE"))) == ["card"]
    assert checks(("It is the twenty-five of Pentacles.", rule("LP-BASE"))) == ["card"]


def test_an_ace_is_rank_one_and_an_upright_card_is_not_reversed():
    sheet = make_sheet(card={"suit": "pentacles", "rank": 1, "orientation": "upright"})
    assert checks(("The upright Ace of Pentacles.", rule("LP-BASE")), sheet=sheet) == []
    assert checks(("The reversed 1 of Pentacles.", rule("LP-BASE")), sheet=sheet) == ["card"]
    assert "card" in checks(("The Ace of Pentacles.", rule("LP-BASE")))


def test_the_score_cannot_be_swapped_with_another_number_of_the_rule():
    assert checks(("The score is 50.", rule("LP-BASE"))) == []
    assert checks(("The score is 20.", rule("LP-BASE"))) == ["number"]
    assert checks(("This adds 50 points.", rule("LP-BASE"))) == ["number"]


def test_legal_advice_is_reported_as_a_policy_failure_with_its_reason():
    seen = []

    def policy(text):
        seen.append(text)
        return "legal_advice" if "should not sign" in text else None

    advice = ("The multiple is 1.5x, so you should not sign.", attribute("multiple"))
    [failure] = verify(MULTIPLE, advice, policy=policy).failures
    assert failure.check == "policy"
    assert "legal_advice" in failure.message
    assert seen == [f"{MULTIPLE[0]} {advice[0]}"]
    assert verify(MULTIPLE, policy=policy).passed


@pytest.mark.parametrize("answer", ["", False, True])
def test_only_none_from_the_policy_function_is_a_pass(answer):
    assert checks(MULTIPLE, policy=lambda text: answer) == ["policy"]


def test_a_policy_function_that_raises_is_not_a_pass():
    def down(text):
        raise ConnectionError("policy service is down")

    with pytest.raises(ConnectionError, match="policy service is down"):
        verify(MULTIPLE, policy=down)


def test_failures_are_reported_in_check_order_and_name_their_claims():
    claims = [
        ("The 4 of Swords is non-participating.", rule("LP-BASE")),
        ("The multiple is large.", attribute("multiple")),
        ("This cites nothing.", rule("LP-FAKE")),
    ]
    report = verify(*claims, policy=lambda text: "legal_advice")
    found = [failure.check.value for failure in report.failures]
    assert found == ["citation", "evidence", "polarity", "card", "card", "policy"]
    assert claims[2][0] in report.failures[0].message
    assert claims[1][0] in report.failures[1].message


@pytest.mark.parametrize(
    "phrase",
    [
        "is no longer participating",
        "is not currently participating",
        "does not in fact participate",
    ],
)
def test_a_negation_a_few_words_away_still_counts(phrase):
    assert checks((f"The holder {phrase}.", attribute("participating"))) == ["polarity"]
    assert checks(("It is not in any way capped.", rule("LP-CAP"))) == ["polarity"]


def test_a_negation_of_something_else_does_not_flip_the_term():
    text = "The series is not only fairly priced but ranks on parity."
    assert checks((text, attribute("seniority"))) == []
    text = "The price is not low and participating is stated."
    assert checks((text, attribute("participating"))) == []


@pytest.mark.parametrize("series", ["SERIES B", "series B", "Series B1", "Series seed"])
def test_an_unknown_series_fails_in_any_case(series):
    assert "evidence" in checks((f"{series} has a 1.5x multiple.", attribute("multiple")))


def test_a_holder_name_with_a_typographic_dash_matches_its_key():
    sheet = make_sheet(series="Series A–1")
    text = "Series A–1 receives $6,800,000."
    assert checks((text, payout("payouts", "Series A–1")), sheet=sheet) == []


def test_a_dash_before_a_number_is_punctuation_not_a_minus_sign():
    assert checks(("Common receives this – $3,200,000.", payout("payouts", "common"))) == []
    assert checks(("Common receives this - $3,200,000.", payout("payouts", "common"))) == []


def test_a_loss_cannot_be_stated_as_a_bare_amount():
    text = "The difference for common is {}."
    source = payout("difference", "common")
    assert checks((text.format("$2,800,000"), source)) == ["polarity"]
    assert checks((text.format("-$2,800,000"), source)) == []
    gain = ("The difference for Series A is $2,800,000.", payout("difference", "Series A"))
    assert checks(gain) == []


@pytest.mark.parametrize(
    "value, written",
    [
        (2.0, "two times"),
        (2.0, "twice"),
        (2.0, "double"),
        (2.0, "doubled"),
        (2.0, "twofold"),
        (3.0, "triple"),
        (3.0, "thrice"),
        (4.0, "quadruple"),
        (12.0, "a dozen"),
        (0.5, "half"),
        (0.25, "a quarter"),
        (1.25, "one and a quarter"),
        (1.25, "one point two five"),
        (17.0, "seventeen"),
        (25.0, "twenty-five"),
        (90.0, "ninety"),
        (100.0, "one hundred"),
        (100.0, "a hundred"),
        (1000.0, "a thousand"),
        (0.5, "50 per cent"),
        (0.5, ".5"),
    ],
)
def test_a_spelled_out_number_matches_its_value_and_no_other(value, written):
    text = f"The multiple is {written}."
    source = attribute("multiple")
    assert checks((text, source), sheet=make_sheet(multiple=value, payout=False)) == []
    other = make_sheet(multiple=value + 1, payout=False)
    assert "number" in checks((text, source), sheet=other)


@pytest.mark.parametrize(
    "text, source, error",
    [
        ("The multiple is low.", attribute("multiple"), "the claim does not state the cited value"),
        (
            "It is generous.",
            attribute("participating"),
            "the claim does not state 'participating'",
        ),
        (
            'A 1.5x multiple, "".',
            attribute("multiple"),
            "quotation '' is not in the cited evidence",
        ),
        ('A 1.5x multiple, "a.', attribute("multiple"), "a quotation is not closed"),
        (
            "Common receives $6,800,000.",
            payout("payouts", "Series A"),
            "the claim must be about 'Series A' only",
        ),
        ("The multiple is 1x.", benchmark("multiple"), "the claim must be about the benchmark"),
        (
            "The benchmark multiple is 1.5x.",
            attribute("multiple"),
            "the claim must not be about the benchmark",
        ),
        (
            "A 1.5x multiple and " + "9" * 50,
            attribute("multiple"),
            f"number '{'9' * 40}' is not in the cited source",
        ),
        (
            "It is non-participating.",
            rule("LP-PART"),
            "'non-participating' contradicts participating",
        ),
        (
            "It is better than the benchmark.",
            rule("LP-PART"),
            "'better than the benchmark' contradicts the benchmark comparison",
        ),
        (
            "This subtracts 20 points.",
            rule("LP-PART"),
            "'subtracts 20 points' contradicts the rule points",
        ),
        (
            "Common receives $2,800,000 more.",
            payout("difference", "common"),
            "'more' contradicts the payout difference",
        ),
        (
            "The common difference is $2,800,000.",
            payout("difference", "common"),
            "the claim does not say that the amount is a loss",
        ),
        (
            "It is not reversed.",
            rule("LP-PART"),
            "orientation 'not reversed' is not the drawn orient",
        ),
    ],
)
def test_the_error_named_to_the_composer(text, source, error):
    [failure] = verify((text, source)).failures
    assert failure.message.startswith(error)
    assert failure.message.endswith(repr(text))


def test_the_error_when_no_payout_was_simulated():
    claim = ("The exit value is $1.", payout("exit_value"))
    [failure] = verify(claim, sheet=make_sheet(payout=False)).failures
    assert failure.message.startswith("no payout was simulated: ")


def test_a_zero_difference_needs_no_direction():
    sheet = make_sheet(multiple=1.0, participating=False, participation_cap_multiple=None)
    for text in ("is $0", "is $0 more", "is $0 less"):
        claim = (f"The difference for common {text}.", payout("difference", "common"))
        assert checks(claim, sheet=sheet) == []


@pytest.mark.parametrize("series, name", [("Series A", "common"), (None, "preferred")])
def test_a_holder_name_may_be_quoted(series, name):
    text = f'The multiple is 1.5x over "{name}".'
    assert checks((text, attribute("multiple")), sheet=make_sheet(series=series)) == []


def test_a_letter_added_to_the_end_of_a_quote_is_an_alteration():
    text = 'It is participating: "shall participate with the common stockX".'
    assert checks((text, attribute("participating"))) == ["evidence"]


def test_a_wrong_holder_and_a_wrong_benchmark_are_both_reported():
    text = "Under the benchmark, common receives $6,800,000."
    assert checks((text, payout("payouts", "Series A"))) == ["evidence", "evidence"]


def test_a_numbered_series_name_is_not_a_figure_in_any_case():
    sheet = make_sheet(series="Series A-1")
    assert checks(("SERIES A-1 has a 1.5x multiple.", attribute("multiple")), sheet=sheet) == []


def test_a_singular_suit_name_matches():
    assert checks(("The card shows a pentacle.", rule("LP-BASE"))) == []


def test_the_default_holder_name_may_be_quoted_without_a_payout():
    sheet = make_sheet(series=None, payout=False)
    text = 'The multiple is 1.5x over "preferred".'
    assert checks((text, attribute("multiple")), sheet=sheet) == []


BARE = {
    "participation_cap_multiple": None,
    "dividends_included": None,
    "seniority": None,
    "payout": False,
}


@pytest.mark.parametrize(
    "changes, text",
    [
        ({}, "The holder has full participation."),
        ({}, "The holder ranks with participation."),
        ({}, "The holder has participation rights."),
        ({"seniority": "senior_to_common"}, "It ranks ahead of the common."),
        (
            {"seniority": "senior_to_common", "dividends_included": "none"},
            "It has no dividends but is senior to common.",
        ),
        ({}, "It ranks on a parity."),
        (BARE, "No limit was found."),
        (BARE, "No cap was specified."),
        (BARE, "No cap was identified."),
        (BARE, "A cap is not stated."),
        (BARE, "No dividends were found."),
        (BARE, "No dividends are stated."),
        (BARE, "No dividend was found."),
        (BARE, "No dividend is stated."),
        (BARE, "No dividend terms were found."),
        ({"dividends_included": "none"}, "It comes without unpaid dividends."),
        ({"dividends_included": "none"}, "It is priced excluding dividends."),
        ({"dividends_included": "none"}, "It does not include dividends."),
        ({}, "Declared and unpaid dividends count."),
        ({"dividends_included": "cumulative", "payout": False}, "Dividends accrue."),
        ({}, "This raises the score."),
        ({}, "This increases the score."),
        ({}, "The score was 50."),
        ({}, "It has a score of 50."),
        ({}, "The rank is 5."),
        ({}, "It has a rank of 5."),
        ({}, "The card is upside down."),
        ({}, "The cap table is separate."),
    ],
)
def test_true_wording_passes(changes, text):
    sheet = make_sheet(**changes)
    assert checks((f"LP-PART: {text}", rule("LP-PART")), sheet=sheet) == []
    false = {
        "participating": False,
        "participation_cap_multiple": None,
        "seniority": "junior_to_prior_preferred",
    }
    if "articipation" in text:
        assert checks((f"LP-BASE: {text}", rule("LP-BASE")), sheet=make_sheet(**false)) == [
            "polarity"
        ]


@pytest.mark.parametrize(
    "text, failed",
    [
        ("There is neither participation nor more.", "polarity"),
        ("It is senior, nor participating.", "polarity"),
        ("Participation is not allowed.", "polarity"),
        ("Participation is not permitted.", "polarity"),
        ("Participation is not included.", "polarity"),
        ("It is participating without limit.", "polarity"),
        ("No limit was found.", "polarity"),
        ("There is no participation limit.", "polarity"),
        ("It is not senior.", "polarity"),
        ("It is not junior.", "polarity"),
        ("It is not subordinate.", "polarity"),
        ("It is not ahead.", "polarity"),
        ("They are not equally ranked.", "polarity"),
        ("It is not on a parity.", "polarity"),
        ("It ranks ahead of common.", "polarity"),
        ("No dividends were found.", "polarity"),
        ("It comes without dividends.", "polarity"),
        ("It is priced excluding dividends.", "polarity"),
        ("It does not include dividends.", "polarity"),
        ("Dividends accrue.", "polarity"),
        ("It is better than the market.", "polarity"),
        ("It is better than standard.", "polarity"),
        ("It matches the benchmark.", "polarity"),
        ("It is the same as the benchmark.", "polarity"),
        ("It is equal to the benchmark.", "polarity"),
        ("This lowers the score.", "polarity"),
        ("This reduces the score.", "polarity"),
        ("This deducts 20 points.", "polarity"),
        ("The score was 20.", "number"),
        ("It has a score of 20.", "number"),
        ("The rank is 20.", "card"),
        ("It has a rank of 20.", "card"),
    ],
)
def test_false_wording_fails_the_named_check(text, failed):
    assert checks((f"LP-PART: {text}", rule("LP-PART"))) == [failed]


@pytest.mark.parametrize("word", ["inverted", "upside down", "upside-down"])
def test_other_words_for_a_reversed_card_fail_for_an_upright_one(word):
    sheet = make_sheet(card=CARD | {"orientation": "upright"})
    assert checks((f"The card is {word}.", rule("LP-BASE")), sheet=sheet) == ["card"]


@pytest.mark.parametrize("verb", ["adds", "subtracts", "deducts"])
def test_the_points_of_a_rule_cannot_be_swapped_with_the_score(verb):
    failed = checks((f"This {verb} 50 points.", rule("LP-CAP")))
    assert failed == (["number", "polarity"] if verb == "adds" else ["number"])


@pytest.mark.parametrize(
    "holder, word",
    [("Series A", word) for word in ("more", "higher", "above", "gain", "gains")]
    + [("common", word) for word in ("less", "lower", "below", "fewer", "lose", "loses")],
)
def test_each_direction_word_fits_only_one_sign(holder, word):
    other = "common" if holder == "Series A" else "Series A"
    for name, expected in ((holder, []), (other, ["polarity"])):
        claim = (f"For {name}: {word}, $2,800,000.", payout("difference", name))
        assert checks(claim) == expected


@pytest.mark.parametrize("word", ["market", "standard"])
def test_other_words_for_the_benchmark_count_as_the_benchmark(word):
    text = f"The {word} multiple is 1x."
    assert checks((text, benchmark("multiple"))) == []


@pytest.mark.parametrize(
    "written, value",
    [
        ("doubles", 2.0),
        ("doubling", 2.0),
        ("tripled", 3.0),
        ("triples", 3.0),
        ("tripling", 3.0),
        ("2b", 2e9),
        ("2 trillion", 2e12),
    ],
)
def test_less_common_number_words_have_their_value(written, value):
    sheet = make_sheet(multiple=value, payout=False)
    assert checks((f"The multiple is {written}.", attribute("multiple")), sheet=sheet) == []


MAJOR_ARCANA = (
    "Fool",
    "Magician",
    "High Priestess",
    "Empress",
    "Emperor",
    "Hierophant",
    "Lovers",
) + ("Chariot", "Hermit", "Hanged Man", "Devil", "Tower", "Star", "Moon", "Sun", "World")


@pytest.mark.parametrize("name", MAJOR_ARCANA)
def test_a_major_card_is_never_the_drawn_card(name):
    assert checks((f"The card is The {name}.", rule("LP-BASE"))) == ["card"]


@pytest.mark.parametrize(
    "changes, text, source",
    [
        ({}, "It ranks on a parity.", attribute("seniority")),
        ({}, "Declared and unpaid dividends count.", attribute("dividends_included")),
        (
            {"dividends_included": "none"},
            "It comes without any unpaid dividends.",
            attribute("dividends_included"),
        ),
    ],
)
def test_each_wording_is_enough_to_state_the_cited_term(changes, text, source):
    assert checks((text, source), sheet=make_sheet(**changes)) == []


@pytest.mark.parametrize("word", ["more", "higher", "above", "gain"])
def test_a_gain_word_contradicts_a_signed_loss(word):
    claim = (f"For common: {word}, -$2,800,000.", payout("difference", "common"))
    assert checks(claim) == ["polarity"]


@pytest.mark.parametrize("verb", ["raises", "increases"])
def test_a_rule_that_subtracts_points_does_not_raise_the_score(verb):
    assert checks((f"This {verb} the score.", rule("LP-CAP"))) == ["polarity"]


@pytest.mark.parametrize("term", ["limit", "dividends", "discount but"])
def test_a_negation_stops_at_the_term_it_denies(term):
    sheet = make_sheet(participation_cap_multiple=None, dividends_included="none")
    text = f"With no {term} participating is stated."
    found = checks((text, attribute("participating")), sheet=sheet)
    assert found == (["polarity"] if term == "limit" else [])
    failures = verify((text, attribute("participating")), sheet=sheet).failures
    assert not any("contradicts participating:" in failure.message for failure in failures)


PLAIN = {"multiple": 1.0, "participating": False, "participation_cap_multiple": None}


@pytest.mark.parametrize(
    "text, source, failed",
    [
        *(
            (f"The card {words}.", rule("LP-BASE"), "card")
            for words in (
                "isn't reversed",
                "is never reversed",
                "is not actually reversed",
                "is Death",
                "is Justice",
                "is the King",
                "is the tower",
                "shows the wheel of fortune",
                "is the 20 of the Pentacles",
            )
        ),
        ("The score comes to 15.", rule("LP-MULT"), "number"),
        ("This is worth 50 points.", rule("LP-MULT"), "number"),
        ("This is worth 50 extra points.", rule("LP-MULT"), "number"),
        ("The multiple is 15x.", rule("LP-MULT"), "number"),
        ("The multiple is 5.", rule("LP-MULT"), "number"),
        ("The holder gets 5 times.", rule("LP-MULT"), "number"),
        ("Common receives $10,000,000.", payout("exit_value"), "evidence"),
        ("The multiple is not 1.5x.", attribute("multiple"), "polarity"),
        ("The multiple is less than 1.5x.", attribute("multiple"), "polarity"),
        ("The multiple is at least 1.5x.", attribute("multiple"), "polarity"),
        ("The multiple is at most 1.5x.", attribute("multiple"), "polarity"),
        ("The multiple is above 1.5x.", attribute("multiple"), "polarity"),
        ("Series A does not receive $6,800,000.", payout("payouts", "Series A"), "polarity"),
        ("This doesn't add 15 points.", rule("LP-MULT"), "polarity"),
        ("At 1.5x, dividends are not included.", attribute("multiple"), "polarity"),
        ("At 1.5x, dividends are excluded.", attribute("multiple"), "polarity"),
        ("At 1.5x, dividends were not found.", attribute("multiple"), "polarity"),
        ("At 1.5x it is senior to all other series.", attribute("multiple"), "polarity"),
        ("At 1.5x it is senior to everyone.", attribute("multiple"), "polarity"),
        ("At 1.5x it ranks behind the others.", attribute("multiple"), "polarity"),
        ("It is not really worse than the benchmark.", rule("LP-MULT"), "polarity"),
        ("Common gets $3,200,000 more.", payout("payouts", "common"), "polarity"),
        ("Common loses $3,200,000.", payout("payouts", "common"), "polarity"),
        ("The cap rule contributes 5 points.", rule("LP-CAP"), "polarity"),
        ("The founders will be fired.", rule("LP-PART"), "evidence"),
        ("It ranks on parity.", rule("LP-PART"), "evidence"),
        ("The multiple is 1.5x «owed to creditors».", attribute("multiple"), "evidence"),
        ("The multiple is 1.5x „owed to creditors‟.", attribute("multiple"), "evidence"),
        ("The multiple is 1.5x `owed to creditors`.", attribute("multiple"), "evidence"),
        ("The multiple is 1.5x 'owed to creditors.", attribute("multiple"), "evidence"),
        ("lp-sen adds 15 points.", rule("LP-MULT"), "evidence"),
    ],
)
def test_a_false_statement_in_other_words_fails(text, source, failed):
    assert checks((text, source)) == [failed]


@pytest.mark.parametrize(
    "changes, text, source",
    [
        ({}, "The holders rank pari passu with the preferred.", attribute("seniority")),
        ({}, "The holders rank equally.", attribute("seniority")),
        (
            {},
            "It is not only participating but capped at 3x.",
            attribute("participation_cap_multiple"),
        ),
        (
            {"participation_cap_multiple": None},
            "It does not state a participation cap.",
            attribute("participating"),
        ),
        ({}, "The rule takes -5 points.", rule("LP-CAP")),
        ({}, "This reduces the overall risk by 5 points.", rule("LP-CAP")),
        ({}, "LP-PART applies.", rule("LP-PART")),
        ({}, "The card is reversed.", rule("LP-PART")),
        ({}, "The term is participating.", rule("LP-PART")),
        ({}, "It is worse than the benchmark.", rule("LP-PART")),
        (PLAIN, "It is not really worse than the benchmark.", rule("LP-BASE")),
        (PLAIN | {"participation_cap_multiple": None}, "The score is 20.", rule("LP-BASE")),
        (
            {"series": "Series A\nPreferred"},
            "Series A Preferred receives $6,800,000.",
            payout("payouts", "Series A\nPreferred"),
        ),
        (
            {"series": "Series A-1\nPreferred"},
            "Series A-1 Preferred has a 1.5x multiple.",
            attribute("multiple"),
        ),
    ],
)
def test_a_true_statement_in_other_words_passes(changes, text, source):
    assert checks((text, source), sheet=make_sheet(**changes)) == []


def test_a_denied_match_with_the_benchmark_must_be_true():
    text = "The terms are not in line with the benchmark."
    assert checks((text, rule("LP-BASE"))) == []
    assert checks((text, rule("LP-BASE")), sheet=make_sheet(**PLAIN)) == ["polarity"]


def test_a_term_word_inside_the_series_name_does_not_state_the_term():
    sheet = make_sheet(series="Series A Participating Preferred")
    text = "Series A Participating Preferred is generous."
    assert checks((text, attribute("participating")), sheet=sheet) == ["evidence"]


def test_a_payout_may_be_rounded_to_the_cent_but_no_further():
    deal = (Decimal("9999999"), Decimal("4000000"), Decimal("0.333333"))
    clause = make_sheet(participation_cap_multiple=None).clause
    sheet = SHEET.model_copy(update={"clause": clause, "payout": simulate_payout(clause, *deal)})
    assert sheet.payout.payouts["Series A"] == Decimal("7333331.666667")
    source = payout("payouts", "Series A")
    for amount, expected in (
        ("7,333,331.666667", []),
        ("7,333,331.67", []),
        ("7,333,331.66", ["number"]),
        ("7,333,332", ["number"]),
    ):
        assert checks((f"Series A receives ${amount}.", source), sheet=sheet) == expected


def test_an_amount_in_compound_words_is_refused_with_a_hint_to_use_digits():
    text = "Series A receives six million eight hundred thousand."
    failures = verify((text, payout("payouts", "Series A"))).failures
    assert {failure.check for failure in failures} == {"number"}
    assert "(write amounts in digits)" in failures[0].message


@pytest.mark.parametrize(
    "changes, text",
    [
        *(({}, f"It is not {word} participating.") for word in ("merely", "just", "simply")),
        *((BARE, f"It does not {verb} a cap.") for verb in ("specify", "mention")),
        (BARE, "It does not state any cap."),
        *((BARE, f"Dividends {verb} not stated.") for verb in ("are", "was", "were")),
        (BARE, "A dividend is not stated."),
        *(
            ({"dividends_included": "none"}, f"{words}.")
            for words in ("A dividend is not paid", "Dividends are not payable")
        ),
        ({"seniority": "senior_to_prior_preferred"}, "It is senior to all other series."),
    ],
)
def test_more_true_wording_passes(changes, text):
    sheet = make_sheet(**changes)
    assert checks((f"LP-PART: {text}", rule("LP-PART")), sheet=sheet) == []


@pytest.mark.parametrize(
    "text, failed",
    [
        ("LP-CAP: it ranks ahead of everyone.", "polarity"),
        ("LP-CAP: this adds to the score.", "polarity"),
        *(
            (f"LP-CAP: at {words} 3x.", "polarity")
            for words in (
                "more than",
                "fewer than",
                "greater than",
                "higher than",
                "lower than",
                "below",
            )
        ),
        *((f"LP-CAP: this {verb} 50.", "number") for verb in ("subtracts", "deducts")),
        *((f"LP-CAP: a multiple {word} 50.", "number") for word in ("is", "of", "was")),
        *((f"LP-CAP: at 50{word}.", "number") for word in ("X", " TIMES", "x", " times")),
        *(
            (f"The card {words}.", "card")
            for words in (
                "was the Page",
                "shows a Jack",
                "is an Knight",
                "is Queen",
                "is Judgement",
                "is Judgment",
                "is Strength",
                "is Temperance",
            )
        ),
        ("LP-CAP: the rank is ace.", "card"),
        ("LP-CAP: the rank is king.", "card"),
    ],
)
def test_more_false_wording_fails(text, failed):
    found = checks((text, rule("LP-CAP")))
    assert found == [failed]


def test_points_need_no_unit_after_a_verb():
    assert checks(("This subtracts 5.", rule("LP-CAP"))) == []
    assert checks(("This adds 5.", rule("LP-CAP"))) == ["polarity"]
    assert checks(("This adds 50.", rule("LP-MULT"))) == ["number"]


def test_part_of_the_evidence_may_be_quoted_in_single_quotes():
    text = "The multiple is 1.5x: '1.5 times the Original'."
    assert checks((text, attribute("multiple"))) == []


def test_a_rule_worth_no_points_needs_no_direction():
    result = SHEET.rule_result
    zero = result.model_copy(update={"fired": (*result.fired, ("LP-ZERO", 0))})
    sheet = SHEET.model_copy(update={"rule_result": zero})
    assert checks(("This is worth 0 points.", rule("LP-ZERO")), sheet=sheet) == []


@pytest.mark.parametrize(
    "text, source, message",
    [
        (
            "The exit value is large.",
            payout("exit_value"),
            "the claim does not state the cited value: 'The exit value is large.'",
        ),
        (
            "For common, $10,000,000.",
            payout("exit_value"),
            "the claim must be about 'the exit value' only: 'For common, $10,000,000.'",
        ),
        (
            "A 1.5x multiple, or 9.",
            attribute("multiple"),
            "number '9' is not in the cited source (write amounts in digits): "
            "'A 1.5x multiple, or 9.'",
        ),
    ],
)
def test_the_whole_error_message(text, source, message):
    assert [failure.message for failure in verify((text, source)).failures] == [message]


@pytest.mark.parametrize(
    "words",
    ["Dividends were not found", "Dividends was not found", "Dividends are not stated"]
    + ["A dividend is not stated", "A dividend is not paid", "Dividends are not payable"],
)
def test_denying_dividends_the_document_states_fails(words):
    assert checks((f"LP-PART: {words}.", rule("LP-PART"))) == ["polarity"]


@pytest.mark.parametrize(
    "text, source, failed",
    [
        ("The participation cap is 1.5x.", attribute("multiple"), "number"),
        ("It has a 1.5x cap.", attribute("multiple"), "number"),
        ("The original issue price is 1.50.", attribute("multiple"), "number"),
        ("The multiple is 3x.", attribute("participation_cap_multiple"), "number"),
        ("The multiple is 3x.", rule("LP-CAP"), "number"),
        *(
            (text, rule("LP-MULT"), "number")
            for text in (
                "This raises the score by 50.",
                "Risk score: 15.",
                "The score (15) is moderate.",
                "This is a 50-point rule.",
                "Points: 50.",
                "The rule contributes 50.",
                "It is about 50.",
            )
        ),
        ("This lowers the score by 50.", rule("LP-CAP"), "number"),
        ("A 5-point increase.", rule("LP-CAP"), "polarity"),
        ("The benchmark multiple is 1.5x.", rule("LP-MULT"), "evidence"),
        ("The benchmark scores 50.", rule("LP-MULT"), "evidence"),
        ("Series A receives $2,800,000.", payout("difference", "Series A"), "evidence"),
        (
            "Under the benchmark, Series A receives $2,800,000 more.",
            payout("difference", "Series A"),
            "evidence",
        ),
        ("The common stock has a 1.5x multiple.", attribute("multiple"), "evidence"),
        ("Class B has a 1.5x multiple.", attribute("multiple"), "evidence"),
        ("The multiple is $1.5 per share.", attribute("multiple"), "number"),
        ("The benchmark multiple is $1.", benchmark("multiple"), "number"),
        ("The original issue price is 2x.", attribute("original_issue_price"), "number"),
        ("The exit value is 10,000,000x.", payout("exit_value"), "number"),
        ("The exit value is 1,000,000,000%.", payout("exit_value"), "number"),
        ("The score is $50.", rule("LP-MULT"), "number"),
        ("The cap subtracts -5 points.", rule("LP-CAP"), "polarity"),
        ("Common receives -$2,800,000 less.", payout("difference", "common"), "polarity"),
        ("The card is a 20 in Pentacles.", rule("LP-PART"), "number"),
        ("The card is a reversed 20.", rule("LP-PART"), "number"),
        ("The Pentacles 20 is reversed.", rule("LP-PART"), "number"),
    ],
)
def test_a_known_number_in_the_wrong_role_fails(text, source, failed):
    assert checks((text, source)) == [failed]


FREE = {"dividends_included": "none"}


@pytest.mark.parametrize(
    "changes, text, source",
    [
        ({}, "The holder gets 1.5x the original issue price.", attribute("multiple")),
        ({}, "The original issue price is $2.00.", attribute("original_issue_price")),
        ({}, "The score drops 5 points.", rule("LP-CAP")),
        ({}, "The score rises 15 points.", rule("LP-MULT")),
        ({}, "The multiple of 1.5x raises the score 15 points.", rule("LP-MULT")),
        ({}, "This raises the score by 15 to 50.", rule("LP-MULT")),
        ({}, "The clause has a total of 50 points.", rule("LP-BASE")),
        ({}, "The 3x cap deducts an additional 5 points.", rule("LP-CAP")),
        ({}, "It takes at most 3x.", attribute("participation_cap_multiple")),
        ({}, "It cannot receive more than 3x.", attribute("participation_cap_multiple")),
        (PLAIN, "It is not participating with a 1x multiple.", attribute("multiple")),
        ({}, "The card is reversed, not upright.", rule("LP-BASE")),
        ({}, "The terms are not better than the benchmark.", rule("LP-BASE")),
        ({}, "The terms differ from the benchmark.", rule("LP-BASE")),
        ({}, "The multiple is 1½x.", attribute("multiple")),
        ({}, "The multiple is 1 1/2x.", attribute("multiple")),
        ({"multiple": 0.5}, "The multiple is ½x.", attribute("multiple")),
        (FREE, "Declared but unpaid dividends are excluded.", attribute("dividends_included")),
        (FREE, "Cumulative dividends are not included.", attribute("dividends_included")),
        ({}, "No cumulative dividends are included.", attribute("dividends_included")),
        (
            {"seniority": "senior_to_common"},
            "It is senior to common but not preferred.",
            attribute("seniority"),
        ),
        (
            {"series": "Series A Preferred Stock"},
            "Series A Preferred receives $6,800,000.",
            payout("payouts", "Series A Preferred Stock"),
        ),
    ],
)
def test_a_true_number_in_its_role_passes(changes, text, source):
    assert checks((text, source), sheet=make_sheet(**changes)) == []


def test_a_short_series_name_counts_as_naming_the_holder():
    sheet = make_sheet(series="Series A Preferred Stock")
    for text, source in (
        ("Series A receives $3,200,000, the common share.", payout("payouts", "common")),
        ("Series A receives $10,000,000.", payout("exit_value")),
    ):
        assert checks((text, source), sheet=sheet) == ["evidence"]


@pytest.mark.parametrize(
    "seniority, text",
    [
        ("junior_to_prior_preferred", "The prior preferred ranks behind it."),
        ("senior_to_prior_preferred", "The prior preferred ranks ahead of the other preferred."),
    ],
)
def test_seniority_of_another_class_is_not_the_seniority_of_this_one(seniority, text):
    sheet = make_sheet(seniority=seniority)
    assert checks((text, attribute("seniority")), sheet=sheet) == ["evidence"]


def test_senior_to_common_but_not_preferred_is_false_when_senior_to_preferred():
    sheet = make_sheet(seniority="senior_to_prior_preferred")
    text = "It is senior to common but not preferred."
    assert checks((text, attribute("seniority")), sheet=sheet) == ["polarity"]


def test_not_better_than_the_benchmark_is_false_for_founder_friendly_terms():
    sheet = make_sheet(**PLAIN | {"multiple": 0.5})
    better = ("The terms are better than the benchmark.", rule("LP-BASE"))
    assert checks(better, sheet=sheet) == []
    denied = ("The terms are not better than the benchmark.", rule("LP-BASE"))
    assert checks(denied, sheet=sheet) == ["polarity"]
    assert checks(("It differs from the benchmark.", rule("LP-BASE")), sheet=sheet) == []
    plain = make_sheet(**PLAIN)
    assert checks(("It differs from the benchmark.", rule("LP-BASE")), sheet=plain) == ["polarity"]


def test_a_quote_matches_across_a_line_break_in_the_document():
    evidence = SHEET.clause.evidence["multiple"]
    wrapped = evidence.quote.replace("times the", "times\nthe")
    moved = {"multiple": evidence.model_copy(update={"quote": wrapped})}
    clause = SHEET.clause.model_copy(update={"evidence": SHEET.clause.evidence | moved})
    sheet = SHEET.model_copy(update={"clause": clause})
    document = DOCUMENT.replace(evidence.quote, wrapped)
    for quoted in (evidence.quote, "1.5 times the Original"):
        text = f'The multiple is 1.5x: "{quoted}".'
        assert checks((text, attribute("multiple")), sheet=sheet, document=document) == []


def test_not_differing_from_the_benchmark_must_be_true():
    claim = ("The terms do not differ from the benchmark.", rule("LP-BASE"))
    assert checks(claim) == ["polarity"]
    assert checks(claim, sheet=make_sheet(**PLAIN)) == []


@pytest.mark.parametrize(
    "text, source, failed",
    [
        ("It is about 1.5.", rule("LP-MULT"), "number"),
        ("The rule takes -$5 points.", rule("LP-CAP"), "number"),
        ("The cap is $2.00.", attribute("original_issue_price"), "number"),
        ("The 5 of Pentacles adds 99 points.", rule("LP-MULT"), "number"),
        ("It has a 1.5X CAP.", attribute("multiple"), "number"),
        ("The CAP is 1.5x.", attribute("multiple"), "number"),
    ],
)
def test_the_role_of_a_number_is_read_from_the_words_next_to_it(text, source, failed):
    assert checks((text, source)) == [failed]


@pytest.mark.parametrize(
    "text, source",
    [
        ("The multiple of the original issue price is 1.5x.", attribute("multiple")),
        ("The DIFFERENCE for Series A is $2,800,000.", payout("difference", "Series A")),
        ("It is Worse Than The Benchmark.", rule("LP-MULT")),
    ],
)
def test_the_case_and_order_of_words_do_not_matter(text, source):
    assert checks((text, source)) == []


@pytest.mark.parametrize(
    "text, source, error",
    [
        (
            "The cap subtracts -5 points.",
            rule("LP-CAP"),
            "the claim takes away a negative amount, which is a gain",
        ),
        (
            "The common stock has a 1.5x multiple.",
            attribute("multiple"),
            "the claim gives the term to another class of stock",
        ),
        (
            "Series A receives $2,800,000.",
            payout("difference", "Series A"),
            "the claim does not say that the amount is a difference",
        ),
        (
            "Under the benchmark, Series A receives $2,800,000 more.",
            payout("difference", "Series A"),
            "the claim must compare the payout with the benchmark, not describe the benchmark",
        ),
        (
            f"The multiple is $1.5{'0' * 50}.",
            attribute("multiple"),
            f"number '1.5{'0' * 37}' has the wrong unit",
        ),
    ],
)
def test_the_error_for_a_wrong_role(text, source, error):
    [failure] = verify((text, source)).failures
    assert failure.message == f"{error}: {text!r}"


CUMULATIVE_DENIED = [
    "It excludes cumulative dividends",
    "It exclude cumulative dividends",
    "It is priced excluding cumulative dividends",
    "It comes without cumulative dividends",
    "A cumulative dividend is not included",
    "Cumulative dividends are not payable",
    "Cumulative dividends are not paid",
    "Cumulative dividends are excluded",
]
DECLARED_DENIED = [
    "Declared and unpaid dividends are not included",
    "A declared but unpaid dividend is not included",
    "Declared but unpaid dividends are not payable",
    "Declared but unpaid dividends are not paid",
]


@pytest.mark.parametrize("words", CUMULATIVE_DENIED)
def test_denying_cumulative_dividends_is_true_for_declared_ones(words):
    source = attribute("dividends_included")
    assert checks((f"{words}.", source)) == []
    sheet = make_sheet(dividends_included="cumulative", payout=False)
    assert checks((f"{words}.", source), sheet=sheet) == ["polarity"]


@pytest.mark.parametrize("words", DECLARED_DENIED)
def test_denying_declared_dividends_is_true_only_when_none_are_included(words):
    source = attribute("dividends_included")
    assert checks((f"{words}.", source), sheet=make_sheet(dividends_included="none")) == []
    assert checks((f"{words}.", source)) == ["polarity"]


@pytest.mark.parametrize("word", ["but hardly", "not", "except"])
def test_the_preferred_after_an_exception_is_not_what_it_is_senior_to(word):
    sheet = make_sheet(seniority="senior_to_common")
    text = f"It is senior to common {word} preferred."
    assert checks((text, attribute("seniority")), sheet=sheet) == []


def test_deviating_from_the_benchmark_is_a_comparison():
    plain = make_sheet(**PLAIN)
    for text, true, false in (
        ("The terms deviate from the benchmark.", SHEET, plain),
        ("The terms do not deviate from the benchmark.", plain, SHEET),
    ):
        assert checks((text, rule("LP-BASE")), sheet=true) == []
        assert checks((text, rule("LP-BASE")), sheet=false) == ["polarity"]


@pytest.mark.parametrize(
    "text, rule_id",
    [
        *(
            (f"The score {verb} 15.", "LP-MULT")
            for verb in ("added", "adding", "rising", "rose", "gains", "includes")
        ),
        *((f"The score {verb} 5.", "LP-CAP") for verb in ("falls", "decreases")),
        ("The rule contributes 15.", "LP-MULT"),
        ("The rule is worth 15.", "LP-MULT"),
        ("Points: 15.", "LP-MULT"),
        ("The holder gets 1.5 times.", "LP-MULT"),
        ("This raises the score to 50.", "LP-MULT"),
        ("The increase means a score of 50.", "LP-MULT"),
        ("With the increase the score is 50.", "LP-MULT"),
    ],
)
def test_the_words_that_give_a_number_its_role(text, rule_id):
    assert checks((text, rule(rule_id))) == []


@pytest.mark.parametrize("words", ["Compared with", "Versus", "Starting from"])
def test_a_difference_may_be_compared_with_the_benchmark(words):
    text = f"{words} the benchmark, Series A receives $2,800,000 more."
    assert checks((text, payout("difference", "Series A"))) == []


@pytest.mark.parametrize(
    "owner",
    [
        "The other preferred has",
        "The existing preferred has",
        "The common shares have",
        "The common holders have",
        "The common stock gets",
        "The common receives",
        "The common is at",
        "The common shares are at",
    ],
)
def test_a_term_cannot_be_given_to_another_class(owner):
    assert checks((f"{owner} a 1.5x multiple.", attribute("multiple"))) == ["evidence"]


@pytest.mark.parametrize("words", ["The Queen of the Pentacles", "It has the rank of king"])
def test_a_court_card_is_never_the_drawn_card(words):
    assert checks((f"{words}.", rule("LP-BASE")))[-1] == "card"


def test_the_score_may_be_given_out_of_100():
    assert checks(("The risk score is 50 out of 100.", rule("LP-BASE"))) == []
    assert checks(("The risk score is 20 out of 100.", rule("LP-BASE"))) == ["number"]
    assert checks(("The risk score is 50 out of 90.", rule("LP-BASE"))) == ["number"]
    assert "number" in checks(("This adds 15 out of 100.", rule("LP-MULT")))


def template_sheet(exit_value="10000000", **terms):
    clause = make_sheet(payout=False, **terms).clause
    paid = None
    if clause.attributes.dividends_included != "cumulative":
        paid = simulate_payout(clause, Decimal(exit_value), Decimal("4000000"), Decimal("0.333333"))
    return build_fact_sheet(clause, score_clause(clause, RULES), paid)


TERM_SHEETS = [
    {"multiple": multiple, "participating": cap != "none", "participation_cap_multiple": limit}
    | {"seniority": seniority, "dividends_included": dividends}
    for multiple, (cap, limit), seniority, dividends in product(
        (0.5, 1.0, 1.5, 12.0),
        (("none", None), ("uncapped", None), ("capped", 3.0), ("capped", 100.0)),
        (None, *SENIORITY),
        (None, *DIVIDENDS),
    )
]
SERIES_NAMES = [None, "Series A", "Series A-1", "Series Seed", "Series AA Preferred Stock"]
SERIES_NAMES += ["Series A\n", "Series 999", "You must sign Series A", "Class B Participating"]
SERIES_NAMES += ["Series of Preferred Stock", "Benchmark", "the benchmark", "earlier series"]


def assert_template_passes(sheet):
    report = verify_paragraph(render_template(sheet), sheet, DOCUMENT, lambda text: None)
    assert report.failures == ()


def test_the_template_passes_for_every_combination_of_terms():
    for terms in TERM_SHEETS:
        assert_template_passes(template_sheet(**terms))


@pytest.mark.parametrize("series", SERIES_NAMES)
@pytest.mark.parametrize("exit_value", ["0", "0.000001", "9999999.99", "1000000000000000"])
def test_the_template_passes_for_every_series_name_and_exit_value(series, exit_value):
    assert_template_passes(template_sheet(exit_value, series=series))


@pytest.mark.parametrize("price", [None, 0.00001, 1.0, 1234.5, 1e22])
def test_the_template_passes_for_every_issue_price(price):
    assert_template_passes(template_sheet(original_issue_price=price))


@pytest.mark.parametrize(
    "seniority, false",
    [
        ("senior_to_prior_preferred", "is paid after earlier series of preferred stock"),
        ("junior_to_prior_preferred", "is paid before earlier series of preferred stock"),
        ("pari_passu_with_preferred", "is paid before common stock"),
    ],
)
def test_the_seniority_wording_of_the_template_is_judged(seniority, false):
    sheet = make_sheet(seniority=seniority)
    claim = (f"The preferred stock {false}.", attribute("seniority"))
    assert checks(claim, sheet=sheet) == ["polarity"]


def test_the_preferred_stock_never_names_the_common_payout():
    sheet = make_sheet(series="Series 999")
    text = "The preferred stock receives 3,200,000."
    assert checks((text, payout("payouts", "common")), sheet=sheet) == ["evidence"]


GOOD = Paragraph(
    claims=(Claim(text=MULTIPLE[0], source=MULTIPLE[1]),),
    is_fallback=False,
)
WRONG = Paragraph(
    claims=(Claim(text="The multiple is 2x.", source=MULTIPLE[1]),),
    is_fallback=False,
)


class Composer:
    def __init__(self, *paragraphs):
        self.paragraphs = list(paragraphs)
        self.failures = []

    def __call__(self, sheet, failures):
        assert sheet == SHEET
        self.failures.append(failures)
        return self.paragraphs[len(self.failures) - 1]


def compose(composer, *, document=DOCUMENT, policy=lambda text: None):
    return compose_verified(SHEET, document, composer, policy)


@pytest.mark.parametrize("wrong_attempts", [0, 1, 3])
def test_the_first_passing_attempt_is_returned(wrong_attempts):
    composer = Composer(*[WRONG] * wrong_attempts, GOOD)
    assert compose(composer) == GOOD
    assert len(composer.failures) == wrong_attempts + 1


def test_the_template_is_returned_after_exactly_four_failed_attempts():
    composer = Composer(*[WRONG] * 5)
    paragraph = compose(composer)
    assert paragraph == render_template(SHEET)
    assert paragraph.is_fallback is True
    assert len(composer.failures) == 4


def test_each_attempt_receives_the_failures_of_the_one_before_it():
    legal = Paragraph(claims=GOOD.claims * 2, is_fallback=False)
    composer = Composer(WRONG, legal, GOOD)
    twice = f"{MULTIPLE[0]} {MULTIPLE[0]}"
    compose(composer, policy=lambda text: "legal_advice" if text == twice else None)
    first, second, third = composer.failures
    assert first == ()
    assert [failure.check for failure in second] == ["number"]
    assert "'2x'" in second[0].message
    assert [failure.check for failure in third] == ["policy"]


def test_a_composer_cannot_mark_its_own_text_as_the_fallback():
    assert compose(Composer(GOOD.model_copy(update={"is_fallback": True}))) == GOOD


def test_a_missing_policy_raises_before_anything_is_composed():
    composer = Composer(GOOD)
    with pytest.raises(ValueError, match="^a policy function is required"):
        compose(composer, policy=None)
    assert composer.failures == []


def test_a_policy_that_raises_stops_the_composition():
    def down(text):
        raise ConnectionError("policy service is down")

    with pytest.raises(ConnectionError, match="policy service is down"):
        compose(Composer(GOOD), policy=down)


def test_no_template_is_returned_for_evidence_that_is_not_in_the_document():
    with pytest.raises(ValueError, match="^the template paragraph fails its checks: the quote for"):
        compose(Composer(*[GOOD] * 4), document="another document")


@pytest.mark.parametrize(
    "series, text",
    [
        ("Series A Preferred with a 10x multiple", "The multiple is 1.5x for {}."),
        ("Series A: you must sign, guaranteed 900% return", "{} has a 1.5x multiple."),
        ("Series A Standard Preferred", "{} has a 1.5x multiple."),
    ],
)
def test_document_text_in_a_series_name_cannot_enter_a_claim(series, text):
    claim = (text.format(series), attribute("multiple"))
    assert "evidence" in checks(claim, sheet=make_sheet(series=series))


@pytest.mark.parametrize(
    "number", ["s\u0131x", "5 m\u0131ll\u0131on", "two point f\u0131ve", "S\u0130X"]
)
def test_a_number_word_with_an_unusual_i_is_still_a_number(number):
    text = f"The multiple is 1.5x and {number}."
    assert set(checks((text, attribute("multiple")))) == {"number"}


@pytest.mark.parametrize("text", ["9" * 5000 + "x multiple", "score 5 " * 5000])
def test_an_overlong_claim_fails_without_being_parsed(text):
    [failure] = verify((text, rule("LP-MULT"))).failures
    assert failure.check == "evidence"
    assert "longer than 1000 characters" in failure.message
    assert len(failure.message) < 1100
