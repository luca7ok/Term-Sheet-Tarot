from decimal import Decimal
from itertools import product

import pytest
from test_verify_checks import DOCUMENT, MULTIPLE, RULES, SHEET, make_sheet

from tarot.schemas.reading import Claim, Paragraph
from tarot.simulation.payout import simulate_payout
from tarot.slice.explain import build_fact_sheet, render_template
from tarot.slice.rules import score_clause
from tarot.slice.verify import compose_verified, verify_paragraph


def paragraph(text):
    return Paragraph(claims=(Claim(text=text, source=MULTIPLE),), is_fallback=False)


GOOD, WRONG = paragraph("The multiple is 1.5x."), paragraph("The multiple is 2x.")
ADVICE = paragraph("The multiple is 1.5x, so sign.")


class Composer:
    def __init__(self, *paragraphs):
        self.paragraphs = paragraphs
        self.failures = []

    def __call__(self, sheet, failures):
        assert sheet == SHEET
        self.failures.append(failures)
        return self.paragraphs[len(self.failures) - 1]


def policy(text):
    return "legal_advice" if "sign" in text else None


def compose(composer, *, document=DOCUMENT, policy=policy):
    return compose_verified(SHEET, document, composer, policy)


@pytest.mark.parametrize("wrong_attempts", [0, 1, 3])
def test_the_first_passing_attempt_is_returned(wrong_attempts):
    composer = Composer(*[WRONG] * wrong_attempts, GOOD)
    assert compose(composer) == GOOD
    assert len(composer.failures) == wrong_attempts + 1


def test_the_template_is_returned_after_exactly_four_failed_attempts():
    composer = Composer(*[WRONG] * 5)
    fallback = compose(composer)
    assert fallback == render_template(SHEET)
    assert fallback.is_fallback is True
    assert len(composer.failures) == 4


def test_each_attempt_receives_only_the_failures_of_the_one_before_it():
    composer = Composer(WRONG, ADVICE, GOOD)
    compose(composer)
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


def test_a_template_that_the_policy_refuses_is_not_returned():
    composer = Composer(*[GOOD] * 4)
    with pytest.raises(ValueError, match="fails its checks: the text breaks the policy: tone$"):
        compose(composer, policy=lambda text: "tone")
    assert len(composer.failures) == 4


def test_no_template_is_returned_for_evidence_that_is_not_in_the_document():
    with pytest.raises(ValueError, match="^the template paragraph fails its checks: the quote for"):
        compose(Composer(*[GOOD] * 4), document="another document")


def assert_template_passes(exit_value="10000000", **terms):
    clause = make_sheet(payout=False, **terms).clause
    paid = None
    if clause.attributes.dividends_included != "cumulative":
        paid = simulate_payout(clause, Decimal(exit_value), Decimal("4000000"), Decimal("0.333333"))
    sheet = build_fact_sheet(clause, score_clause(clause, RULES), paid)
    report = verify_paragraph(render_template(sheet), sheet, DOCUMENT, lambda text: None)
    assert report.failures == ()


def test_the_template_passes_for_every_combination_of_terms():
    participation = [(False, None), (True, None), (True, 3.0), (True, 100.0)]
    seniority = [None, "senior_to_common", "senior_to_prior_preferred"]
    seniority += ["pari_passu_with_preferred", "junior_to_prior_preferred"]
    dividends = [None, "none", "declared_unpaid_only", "cumulative"]
    for multiple, (participating, cap), rank, included in product(
        (0.5, 1.0, 1.5, 12.0), participation, seniority, dividends
    ):
        assert_template_passes(
            multiple=multiple,
            participating=participating,
            participation_cap_multiple=cap,
            seniority=rank,
            dividends_included=included,
        )


@pytest.mark.parametrize(
    "series",
    [None, "Series A", "Series A-1", "Series Seed", "Series AA Preferred Stock", "Series A\n"]
    + ["Series 999", "You must sign Series A", "Class B Participating", "earlier series"]
    + ["Series of Preferred Stock", "Benchmark", "the benchmark"],
)
def test_the_template_passes_for_every_series_name_and_exit_value(series):
    for exit_value in ("0", "0.000001", "9999999.99", "1000000000000000"):
        assert_template_passes(exit_value, series=series)


@pytest.mark.parametrize("price", [None, 0.00001, 1.0, 1234.5, 1e22])
def test_the_template_passes_for_every_issue_price(price):
    assert_template_passes(original_issue_price=price)
