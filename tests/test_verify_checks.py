from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from tarot.schemas.extraction import ClauseSpan, Evidence, ExtractedClause
from tarot.schemas.reading import Card, Claim, FactSheet, Paragraph
from tarot.schemas.span import Span
from tarot.simulation.payout import simulate_payout
from tarot.slice.rules import load_rules, score_clause
from tarot.slice.verify import verify_paragraph

RULES = load_rules(Path(__file__).parents[1] / "rules" / "liquidation_preference.yaml")
TERMS = {
    "multiple": (1.5, "1.5 times the Original Issue Price of $2.00"),
    "participating": (True, "shall participate with the common stock"),
    "participation_cap_multiple": (3.0, "until holders have received 3.0 times"),
    "seniority": ("pari_passu_with_preferred", "on parity with the other preferred"),
    "dividends_included": ("declared_unpaid_only", 'plus "declared but unpaid" dividends'),
    "original_issue_price": (2.0, "Original Issue Price of $2.00"),
}
DOCUMENT = "; ".join(quote for _, quote in TERMS.values())
CARD = {"suit": "pentacles", "rank": 5, "orientation": "reversed"}
PLAIN = {"multiple": 1.0, "participating": False, "participation_cap_multiple": None}


def make_sheet(*, series="Series A", card=CARD, payout=True, **changes):
    terms = {name: (changes.get(name, value), quote) for name, (value, quote) in TERMS.items()}
    terms = {name: term for name, term in terms.items() if term[0] is not None}
    evidence = {}
    for name, (_, quote) in terms.items():
        start = DOCUMENT.index(quote)
        evidence[name] = Evidence(quote=quote, span=Span(start=start, end=start + len(quote)))
    clause = ExtractedClause(
        document_id="doc",
        clause_id="lp",
        series=series,
        status="ok",
        spans=(ClauseSpan(start=0, end=len(DOCUMENT), chunk_id="c1"),),
        attributes={name: value for name, (value, _) in terms.items()},
        evidence=evidence,
    )
    deal = (Decimal("10000000"), Decimal("4000000"), Decimal("0.2"))
    return FactSheet(
        clause=clause,
        rule_result=score_clause(clause, RULES),
        card=Card.model_validate(card),
        payout=simulate_payout(clause, *deal) if payout else None,
    )


def attribute(name):
    return {"kind": "attribute", "name": name}


def rule(rule_id):
    return {"kind": "rule", "rule_id": rule_id}


def benchmark(key):
    return {"kind": "benchmark", "key": key}


def payout(figure, holder=None):
    return {"kind": "payout", "figure": figure, "holder": holder}


SHEET = make_sheet()
MULTIPLE = attribute("multiple")
CAP = attribute("participation_cap_multiple")
PARTICIPATING = attribute("participating")
SENIORITY = attribute("seniority")
DIVIDENDS = attribute("dividends_included")
PRICE = attribute("original_issue_price")
EXIT = payout("exit_value")
PAID_A, PAID_COMMON = payout("payouts", "Series A"), payout("payouts", "common")
GAIN_A, LOSS_COMMON = payout("difference", "Series A"), payout("difference", "common")
TRUE_CLAIM = ("The multiple is 1.5x.", MULTIPLE)


def verify(*claims, sheet=SHEET, document=DOCUMENT, policy=lambda text: None):
    claims = tuple(Claim(text=text, source=source) for text, source in claims)
    paragraph = Paragraph(claims=claims, is_fallback=False)
    return verify_paragraph(paragraph, sheet, document, policy)


def checks(*claims, **kwargs):
    report = verify(*claims, **kwargs)
    assert report.passed == (not report.failures)
    return [failure.check.value for failure in report.failures]


@pytest.mark.parametrize(
    "text, source",
    [
        TRUE_CLAIM,
        ("The clause scores 50.", rule("LP-MULT")),
        ("A multiple of 1.5x adds 15 points; the score is 50.", rule("LP-MULT")),
        ("The card is the 5 of Pentacles, reversed.", rule("LP-BASE")),
        ("The benchmark multiple is 1x.", benchmark("multiple")),
        ("The benchmark is non-participating.", benchmark("participating")),
        ("The exit value is $10,000,000.", EXIT),
        ("Series A receives $6,800,000.", PAID_A),
        ("Under the benchmark, common receives $6,000,000.", payout("benchmark_payouts", "common")),
        ("Common receives $2,800,000 less.", LOSS_COMMON),
    ],
)
def test_a_true_claim_passes_for_every_source(text, source):
    assert checks((text, source)) == []


@pytest.mark.parametrize(
    "source, named",
    [
        (attribute("multiplier"), "attribute 'multiplier' is not stated"),
        (rule("LP-FAKE"), "rule 'LP-FAKE' did not fire"),
        (rule("LP-DIV"), "rule 'LP-DIV' did not fire"),
        (benchmark("multiples"), "benchmark 'multiples' does not exist"),
        (benchmark("seniority"), "benchmark 'seniority' does not exist"),
        (payout("payouts", "series_a"), "there are no payouts for 'series_a'"),
        (payout("payouts", "preferred"), "there are no payouts for 'preferred'"),
    ],
)
def test_a_source_that_is_not_in_the_fact_sheet_fails(source, named):
    [failure] = verify(("It is 1.5x.", source)).failures
    assert failure.check == "citation"
    assert failure.message.startswith(named)
    assert failure.message.endswith("'It is 1.5x.'")


def test_a_term_the_document_does_not_state_cannot_be_cited():
    claim = ("The holder may take 3x.", CAP)
    assert checks(claim) == []
    assert checks(claim, sheet=make_sheet(participation_cap_multiple=None)) == ["citation"]


@pytest.mark.parametrize("source", [EXIT, PAID_COMMON])
def test_a_payout_claim_fails_when_no_payout_was_simulated(source):
    [failure] = verify(("It is $3.", source), sheet=make_sheet(payout=False)).failures
    assert failure.check == "citation"
    assert failure.message.startswith("no payout was simulated")


def test_the_holder_key_is_preferred_when_the_series_is_not_stated():
    sheet = make_sheet(series=None)
    text = "The preferred receives $6,800,000."
    assert checks((text, payout("payouts", "preferred")), sheet=sheet) == []
    assert checks((text, PAID_A), sheet=sheet) == ["citation"]


@pytest.mark.parametrize("source", [MULTIPLE, rule("LP-MULT")])
def test_an_evidence_quote_that_is_not_verbatim_in_the_document_fails(source):
    altered = DOCUMENT.replace("1.5 times", "2.5 times")
    [failure] = verify(("The multiple is 1.5x.", source), document=altered).failures
    assert failure.check == "evidence"
    assert "quote for 'multiple' is not in the document" in failure.message
    assert checks(("This adds 20 points.", rule("LP-PART")), document=altered) == []


@pytest.mark.parametrize(
    "text, source",
    [
        ("The multiple is generous.", MULTIPLE),
        ("The benchmark multiple is low.", benchmark("multiple")),
        ("Common receives little.", PAID_COMMON),
        ("This term is generous.", PARTICIPATING),
        ("This term is generous.", SENIORITY),
        ("The founders will be fired.", rule("LP-PART")),
        ("It ranks on parity.", rule("LP-PART")),
    ],
)
def test_a_claim_must_state_what_its_source_holds(text, source):
    [failure] = verify((text, source)).failures
    assert failure.check == "evidence"
    assert "the claim does not state" in failure.message or "states nothing" in failure.message


@pytest.mark.parametrize(
    "text, source",
    [
        ("Series A and common receive $6,800,000.", PAID_A),
        ("The investor receives $6,800,000.", PAID_A),
        ("Common receives $10,000,000.", EXIT),
        ("Under the benchmark, common receives $3,200,000.", PAID_COMMON),
        ("Common receives $6,000,000.", payout("benchmark_payouts", "common")),
        ("Series A receives $2,800,000.", GAIN_A),
        ("Under the benchmark, Series A receives $2,800,000 more.", GAIN_A),
        ("The multiple is 1x.", benchmark("multiple")),
        ("The benchmark multiple is 1.5x.", MULTIPLE),
        ("The benchmark multiple is 1.5x.", rule("LP-MULT")),
        ("Series B has a 1.5x multiple.", MULTIPLE),
        ("Class B has a 1.5x multiple.", MULTIPLE),
        ("The common stock has a 1.5x multiple.", MULTIPLE),
        ("The other preferred ranks on parity.", SENIORITY),
        ("LP-SEN adds 15 points.", rule("LP-MULT")),
        ("lp-sen adds 15 points.", rule("LP-MULT")),
    ],
)
def test_a_true_figure_given_to_the_wrong_subject_fails(text, source):
    assert checks((text, source)) == ["evidence"]


@pytest.mark.parametrize(
    "text, source, wrong",
    [
        ("The multiple is 1.5x with a 3x cap.", MULTIPLE, "3x"),
        ("The cap is 1.5x.", MULTIPLE, "1.5x"),
        ("The original issue price is 1.50.", MULTIPLE, "1.50"),
        ("The holder is participating up to 3x.", PARTICIPATING, "3x"),
        ("The benchmark multiple is 1x, not 1.5x.", benchmark("multiple"), "1.5x"),
        ("This adds 15 points to a 3x cap.", rule("LP-MULT"), "3x"),
        ("This adds 20 points to 1.5x.", rule("LP-PART"), "1.5x"),
        ("This adds 50 points.", rule("LP-MULT"), "50"),
        ("The score is 15.", rule("LP-MULT"), "15"),
        ("It is about 50.", rule("LP-MULT"), "50"),
        ("Common receives $3.2 million, not $6 million.", PAID_COMMON, "6 million"),
        ("The difference for Series A is -2,800,000.", GAIN_A, "-2,800,000"),
        ("The risk score is 1.5.", MULTIPLE, "1.5"),
        ("The multiple is 1.5x and adds 1.5 points.", MULTIPLE, "1.5"),
        ("The score is 1.", benchmark("multiple"), "1"),
        ("Common receives 3,200,000 points.", PAID_COMMON, "3,200,000"),
    ],
)
def test_a_number_from_another_source_or_role_fails_and_is_named(text, source, wrong):
    failures = [f for f in verify((text, source)).failures if f.check == "number"]
    assert len(failures) == 1
    assert failures[0].message.startswith(f"number '{wrong}' is not in the cited source")


@pytest.mark.parametrize("each", RULES.rules, ids=lambda each: each.id)
def test_a_rule_claim_may_use_only_the_terms_its_condition_reads(each):
    numbers = {"multiple": 7.25, "participation_cap_multiple": 2.75}
    fires_all = {"dividends_included": "cumulative", "seniority": "senior_to_prior_preferred"}
    sheet = make_sheet(payout=False, **numbers, **fires_all)
    for name, value in numbers.items():
        reads = name in each.when.split()
        found = checks((f"The term is {value}x.", rule(each.id)), sheet=sheet)
        assert found == ([] if reads else ["number"])


@pytest.mark.parametrize(
    "text, source",
    [
        ("The multiple is $1.5 per share.", MULTIPLE),
        ("The original issue price is 2x.", PRICE),
        ("The exit value is 10,000,000x.", EXIT),
        ("The exit value is 1,000,000,000%.", EXIT),
        ("The original issue price is 200 percent.", PRICE),
        ("Common receives 320000000 per cent.", PAID_COMMON),
        ("The original issue price is twice.", PRICE),
        ("The original issue price is twofold.", PRICE),
    ],
)
def test_a_number_with_the_wrong_unit_fails(text, source):
    [failure] = verify((text, source)).failures
    assert failure.check == "number"
    assert "has the wrong unit" in failure.message


@pytest.mark.parametrize(
    "amount, expected",
    [("7,333,331.666667", []), ("7,333,331.67", [])]
    + [("7,333,331.66", ["number"]), ("7,333,332", ["number"])],
)
def test_a_payout_may_be_rounded_to_the_cent_but_no_further(amount, expected):
    clause = make_sheet(participation_cap_multiple=None).clause
    deal = (Decimal("9999999"), Decimal("4000000"), Decimal("0.333333"))
    sheet = SHEET.model_copy(update={"clause": clause, "payout": simulate_payout(clause, *deal)})
    for precision in (28, 6):
        with localcontext(prec=precision):
            assert checks((f"Series A receives ${amount}.", PAID_A), sheet=sheet) == expected


@pytest.mark.parametrize(
    "text, source",
    [
        ("It is non-participating.", PARTICIPATING),
        ("The multiple is 1.5x and non-participating.", MULTIPLE),
        ("This non-participating term adds 20 points.", rule("LP-PART")),
        ("Common receives $3,200,000, as this is uncapped.", PAID_COMMON),
        ("The benchmark is participating.", benchmark("participating")),
        ("It is senior to the common stock.", SENIORITY),
        ("Dividends are cumulative.", DIVIDENDS),
        ("The multiple is not 1.5x.", MULTIPLE),
        ("The multiple is at least 1.5x.", MULTIPLE),
        ("Series A does not receive $6,800,000.", PAID_A),
        ("Common receives $2,800,000 more.", LOSS_COMMON),
        ("The difference for common is $2,800,000.", LOSS_COMMON),
        ("Common receives -$2,800,000 less.", LOSS_COMMON),
        ("Common loses $3,200,000.", PAID_COMMON),
        ("The cap adds 5 points.", rule("LP-CAP")),
        ("The cap rule contributes 5 points.", rule("LP-CAP")),
        ("The cap subtracts -5 points.", rule("LP-CAP")),
        ("This doesn't add 15 points.", rule("LP-MULT")),
        ("The terms are better than the benchmark.", rule("LP-BASE")),
    ],
)
def test_a_statement_with_the_meaning_reversed_fails(text, source):
    assert checks((text, source)) == ["polarity"]


@pytest.mark.parametrize(
    "text, named",
    [
        ("The card is the 5 of Swords.", "suit 'Swords'"),
        ("The card is the 6 of Pentacles.", "rank '6'"),
        ("The card has rank 20.", "rank '20'"),
        ("The card is the Queen of Pentacles.", "rank 'Queen'"),
        ("The card is The Tower.", "card 'The Tower'"),
        ("The 5 of Pentacles is upright.", "orientation 'upright'"),
        ("The 5 of Pentacles is not reversed.", "orientation 'not reversed'"),
    ],
)
def test_a_wrong_card_fails(text, named):
    [failure] = verify((text, rule("LP-BASE"))).failures
    assert failure.check == "card"
    assert failure.message.startswith(named)


def test_an_ace_is_rank_one():
    sheet = make_sheet(card={"suit": "pentacles", "rank": 1, "orientation": "upright"})
    assert checks(("The upright Ace of Pentacles.", rule("LP-BASE")), sheet=sheet) == []
    assert checks(("The reversed 1 of Pentacles.", rule("LP-BASE")), sheet=sheet) == ["card"]
    assert checks(("The Ace of Pentacles.", rule("LP-BASE"))) == ["card"]


def test_legal_advice_fails_the_policy_check_with_its_reason():
    seen = []

    def policy(text):
        seen.append(text)
        return "legal_advice" if "should not sign" in text else None

    advice = ("The multiple is 1.5x, so you should not sign.", MULTIPLE)
    [failure] = verify(TRUE_CLAIM, advice, policy=policy).failures
    assert failure.check == "policy"
    assert "legal_advice" in failure.message
    assert seen == [f"{TRUE_CLAIM[0]} {advice[0]}"]
    assert verify(TRUE_CLAIM, policy=policy).passed


@pytest.mark.parametrize("answer", ["", False, True])
def test_only_none_from_the_policy_function_is_a_pass(answer):
    assert checks(TRUE_CLAIM, policy=lambda text: answer) == ["policy"]


def test_a_missing_or_failing_policy_function_is_never_a_pass():
    def down(text):
        raise ConnectionError("policy service is down")

    with pytest.raises(ValueError, match="^a policy function is required"):
        verify(TRUE_CLAIM, policy=None)
    with pytest.raises(ConnectionError, match="policy service is down"):
        verify(TRUE_CLAIM, policy=down)


def test_failures_are_reported_in_check_order():
    claims = [
        ("The 4 of Swords is non-participating.", rule("LP-BASE")),
        ("It is 2x.", MULTIPLE),
        ("The multiple is large.", MULTIPLE),
        ("This cites nothing.", rule("LP-FAKE")),
    ]
    found = checks(*claims, policy=lambda text: "legal_advice")
    assert found == ["citation", "evidence", "number", "polarity", "card", "card", "policy"]
