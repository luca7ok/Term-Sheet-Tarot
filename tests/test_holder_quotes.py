import pytest
from test_rules_control import extract, quoted

from tarot.ontology.clauses import ClauseType, VetoMatter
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


NVCA_LIST = (
    "At any time when at least 100,000 shares of Preferred Stock (subject to appropriate "
    "adjustment in the event of any stock dividend, stock split or other similar "
    "recapitalization) are outstanding, the Corporation shall not, either directly or indirectly "
    "by amendment, merger, consolidation or otherwise, do any of the following without (in "
    "addition to any other vote required by law) the written consent or affirmative vote of the "
    "holders of at least a majority of the outstanding shares of Preferred Stock, voting as a "
    "separate class: (a) liquidate, dissolve or wind up the Corporation, or effect any merger or "
    "consolidation; (b) amend, alter or repeal any provision of the Certificate of Incorporation "
    "or Bylaws; (c) create any capital stock unless the same ranks junior to the Preferred Stock "
    "with respect to dividends, liquidation and redemption; (d) purchase or redeem, or pay any "
    "dividend on, any capital stock other than (i) dividends on the Preferred Stock as authorized"
    " herein, and (ii) repurchases from former employees at the original price as approved by the"
    " Board of Directors; (e) incur any indebtedness for borrowed money above $500,000, unless it"
    " has the prior approval of the Board of Directors; or (f) increase or decrease the "
    "authorized number of directors."
)


def test_a_standard_list_of_protective_provisions_is_accepted():
    whole_list = NVCA_LIST[NVCA_LIST.index("(a)") : -1]
    stated = {
        "veto_matters": (ALL_MATTERS, whole_list),
        "voting_threshold": ("majority", "a majority of the outstanding shares of Preferred"),
    }
    assert score(PP, NVCA_LIST, **stated) == 20
    assert veto_status(ALL_MATTERS, "", NVCA_LIST, NVCA_LIST) is Status.ok


@pytest.mark.parametrize(
    ("matters", "quote", "block"),
    [
        (["dividends"], "pay any dividend", CONSENT.format(MAJORITY, SEVEN)),
        ([], "the Company shall not", CONSENT.format(MAJORITY, SEVEN)),
        (["dividends"], "(d) purchase or redeem, or pay any dividend", NVCA_LIST),
        (
            ["amend_charter"],
            "amend its charter",
            CONSENT.format(MAJORITY, "(i) amend its charter. (ii) pay any dividend"),
        ),
        (
            ["dividends"],
            "Pay any dividend",
            CONSENT.format(MAJORITY, "do any of these: 1. Amend its charter. 2. Pay any dividend"),
        ),
    ],
)
def test_a_quote_of_one_list_item_is_not_the_whole_list(matters, quote, block):
    assert veto_status(matters, "", quote, block) is Status.needs_review


def test_a_list_with_a_full_stop_after_each_item_is_read_as_one_list():
    listed = "(i) amend its charter. (ii) pay any dividend"
    assert veto_status(["amend_charter", "dividends"], listed) is Status.ok


def test_an_empty_veto_list_needs_a_sentence_without_any_known_matter():
    block = CONSENT.format(MAJORITY, "change its name")
    assert veto_status([], "", "shall not change its name", block) is Status.ok


NO_PREFERRED_VETO = [
    "Without the consent of the holders of a majority of the Common Stock, the Company shall not "
    "pay any dividend.",
    "Without the consent of the holders of a majority of the Common Stock, the Company shall not "
    "pay any dividend to the holders of Preferred Stock.",
    "Without the consent of the holders of the Senior Notes, the Company shall not pay any "
    "dividend on the Preferred Stock.",
    "Without Board approval, the Company shall not pay any dividend to the holders of Preferred "
    "Stock.",
    "Without the consent of the Series A Director or the Preferred holders, the Company shall not "
    "pay any dividend.",
    "Without Board consent or the consent of the Preferred holders, the Company shall not pay any "
    "dividend.",
    "Approval of the Preferred holders is unnecessary to pay any dividend.",
    "Approval of the Preferred holders shall not be necessary to pay any dividend.",
    "The Company shall not pay any dividend to the Preferred holders each year.",
]


@pytest.mark.parametrize("block", NO_PREFERRED_VETO)
def test_a_veto_that_the_preferred_do_not_hold_needs_review(block):
    assert veto_status(["dividends"], "", "pay any dividend", block) is Status.needs_review


@pytest.mark.parametrize(
    "block",
    [
        "The Company shall not pay any dividend without the Preferred holders' consent.",
        "The Company shall not pay any dividend without the approval, by vote or written consent, "
        "of the holders of at least 60% of the Series B Preferred.",
        "The Company shall not pay any dividend unless the holders of a majority of the Preferred "
        "Stock approve.",
        "The affirmative vote of the holders of a majority of the shares of Series A Stock is "
        "required to pay any dividend.",
        "So long as any Preferred Stock is outstanding, the Company shall not pay any dividend "
        "without the written consent of the Requisite Holders.",
        "Without the consent of the holders of a majority of the Preferred Stock (voting on an "
        "as-converted to Common Stock basis), the Company shall not pay any dividend.",
        "Without the required consent of the Preferred holders, the Company shall not pay any "
        "dividend.",
        "The Company shall not pay any dividend without the consent of the Preferred holders. "
        "C. Notwithstanding the foregoing, the Company may incur indebtedness.",
    ],
)
def test_common_wordings_of_a_preferred_veto_are_accepted(block):
    assert veto_status(["dividends"], "", "pay any dividend", block) is Status.ok


def threshold_status(value, quote, block):
    return read(PP, block, voting_threshold=(value, quote)).status


@pytest.mark.parametrize(
    ("group", "quote"),
    [
        ("a two-thirds majority of the Preferred Stock", "majority of the Preferred Stock"),
        ("a super-majority of the Preferred Stock", "majority of the Preferred Stock"),
        ("the holders of a majority (but not less than 67%) of the Preferred Stock", None),
        ("a majority of at least sixty percent of the Preferred Stock", None),
        ("a majority, and not less than four-fifths, of the Preferred Stock", None),
        ("a majority (at least 75 per cent) of the Preferred Stock", None),
        ("not less than 51%, being a majority, of the Preferred Stock", "a majority"),
        ("a majority of at least 3/5 of the Preferred Stock", None),
        ("the holders of a majority of the Preferred Stock, or two-thirds after 2026", None),
    ],
)
def test_a_supermajority_is_never_read_as_a_majority(group, quote):
    block = CONSENT.format(group, SEVEN)
    for cut in (quote or group, "majority"):
        assert threshold_status("majority", cut, block) is Status.needs_review


@pytest.mark.parametrize(
    "group",
    [
        "a two-thirds majority of the Preferred Stock",
        "a super-majority of the Preferred Stock",
        "a majority of at least sixty percent of the Preferred Stock",
        "a majority (but not less than 67%) of the Preferred Stock",
    ],
)
def test_a_supermajority_scores_30(group):
    stated = {
        "veto_matters": (ALL_MATTERS, SEVEN),
        "voting_threshold": ("supermajority", group),
    }
    assert score(PP, CONSENT.format(group, SEVEN), **stated) == 30


@pytest.mark.parametrize("words", ["less than a majority", "up to a majority", "fewer than 60%"])
def test_an_upper_limit_is_not_a_threshold(words):
    block = CONSENT.format(f"the holders of {words} of the Preferred Stock", SEVEN)
    for value in ("majority", "supermajority"):
        assert threshold_status(value, words, block) is Status.needs_review


@pytest.mark.parametrize(
    ("value", "quote", "block"),
    [
        ("majority", "a majority", CONSENT.format(MAJORITY, SEVEN)),
        ("majority", "not less than a majority", "It needs the consent of {} of the Preferred."),
        ("majority", "more than 50% of the Preferred", "It needs the consent of {}."),
        ("majority", "at least fifty percent (50%) of the Preferred", "It needs the vote of {}."),
        ("supermajority", "three-fifths of the Preferred", "It needs the consent of {}."),
        ("supermajority", "fifty-one percent of the Preferred", "It needs the consent of {}."),
        ("supermajority", "75 per cent of the Preferred", "It needs the consent of {}."),
        ("supermajority", "at least 66 2/3% of the Series B Preferred", "It needs the vote of {}."),
        (
            "majority",
            MAJORITY,
            "So long as at least 60% of the Preferred Stock remains outstanding, the consent of {} "
            "is required to sell more than 75% of the assets.",
        ),
        (
            "majority",
            "a majority of the Preferred",
            "The Company shall not, without the consent of the holders of {} Stock, sell more than "
            "75% of its assets.",
        ),
    ],
)
def test_common_wordings_of_a_threshold_are_accepted(value, quote, block):
    assert threshold_status(value, quote, block.format(quote)) is Status.ok


@pytest.mark.parametrize(
    ("quote", "block"),
    [
        ("the holders of a majority", CONSENT.format("{} of the Common Stock", SEVEN)),
        (
            "a majority of the Common Stock",
            "Without the consent of the Preferred holders and the holders of {}, it may not merge.",
        ),
        ("a majority of the Board", "Without the consent of {}, no dividend goes to Preferred."),
    ],
)
def test_the_vote_of_another_group_is_not_the_threshold(quote, block):
    assert threshold_status("majority", quote, block.format(quote)) is Status.needs_review
