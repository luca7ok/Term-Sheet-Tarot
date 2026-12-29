import pytest
from test_rules_control import extract, quoted

from tarot.ontology.clauses import ClauseType, DragHolder, VetoMatter
from tarot.schemas.status import Status
from tarot.slice.rules import rules_for, score_clause

DA = ClauseType.drag_along
PP = ClauseType.protective_provisions
ALL_MATTERS = list(VetoMatter)
SEVEN = (
    "amend its Certificate of Incorporation, issue any stock senior to the Preferred Stock, change "
    "the number of directors, pay any dividend, sell substantially all of its assets, incur "
    "indebtedness above $100,000 or redeem any shares"
)
MAJORITY = "the holders of a majority of the Preferred Stock"
CONSENT = "Without the consent of {}, the Company shall not {}."


def read(clause_type, block, **stated):
    reply = {name: quoted(value, quote) for name, (value, quote) in stated.items()}
    extracted, _ = extract(clause_type, block, reply)
    return extracted


def veto_status(matters, listed, quote=None, block=None):
    block = block or CONSENT.format(MAJORITY, listed)
    return read(PP, block, veto_matters=(matters, quote or listed)).status


def score(clause_type, block, **stated):
    extracted = read(clause_type, block, **stated)
    assert extracted.status is Status.ok
    return score_clause(extracted, rules_for(clause_type)).score


@pytest.mark.parametrize(
    ("listed", "right", "wrong"),
    [
        (
            "issue or sell any shares of capital stock of the Company or incur any indebtedness",
            ["debt_above_threshold"],
            ["debt_above_threshold", "liquidation_or_sale"],
        ),
        (
            "make any acquisition of another business",
            [],
            ["liquidation_or_sale"],
        ),
        (
            "incur indebtedness on a consolidated basis",
            ["debt_above_threshold"],
            ["debt_above_threshold", "liquidation_or_sale"],
        ),
        (
            "redeem any shares, other than in connection with dividends payable in Common Stock",
            ["redemption"],
            ["redemption", "dividends"],
        ),
        (
            "redeem any shares (except for shares issued as dividends)",
            ["redemption"],
            ["redemption", "dividends"],
        ),
        (
            "amend its charter, provided that nothing in this Section limits the right of the "
            "Company to incur indebtedness",
            ["amend_charter"],
            ["amend_charter", "debt_above_threshold"],
        ),
        (
            "pay any dividend; the Company may incur indebtedness at any time",
            ["dividends"],
            ["dividends", "debt_above_threshold"],
        ),
        (
            "create any security senior to the Preferred Stock with respect to dividends, incur "
            "any indebtedness, or sell substantially all of its assets",
            ["new_senior_security", "debt_above_threshold", "liquidation_or_sale"],
            ["new_senior_security"],
        ),
        (
            "pay any dividend or approve a liquidation of the Company",
            ["dividends", "liquidation_or_sale"],
            ["dividends"],
        ),
        (
            "reduce the liquidation preference or pay any dividend",
            ["dividends"],
            ["dividends", "liquidation_or_sale"],
        ),
    ],
)
def test_only_the_matters_that_the_list_names_are_accepted(listed, right, wrong):
    assert veto_status(right, listed) is Status.ok
    assert veto_status(wrong, listed) is Status.needs_review


def test_a_quote_that_runs_into_the_next_sentence_needs_review():
    quote = "pay any dividend. The Company may incur indebtedness"
    block = CONSENT.format(MAJORITY, f"{quote} at any time")
    assert veto_status(["dividends", "debt_above_threshold"], "", quote, block) is (
        Status.needs_review
    )
    assert veto_status(["dividends"], "", "pay any dividend", block) is Status.ok


def test_an_exception_that_may_hide_the_rest_of_the_list_needs_review():
    listed = "pay any dividend, other than dividends in Common Stock, incur debt or redeem shares"
    assert veto_status(["dividends"], listed) is Status.needs_review
