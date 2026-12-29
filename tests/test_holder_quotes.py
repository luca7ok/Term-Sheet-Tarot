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
    listed = "incur debt, other than for the purchase, lease or redemption of equipment"
    assert veto_status(["debt_above_threshold", "redemption"], listed) is Status.needs_review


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


def test_an_exception_before_the_list_is_not_a_matter():
    block = f"Except for a stock dividend, {CONSENT.format(MAJORITY, 'redeem any shares')}"
    assert veto_status(["redemption"], "", "redeem any shares", block) is Status.ok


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
        "Without the consent of the Preferred holders, the Company shall not: (a) pay any "
        "dividend; or (b) change the budget that has the approval of the Board.",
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
        (
            "the holders",
            "Without the consent of {} of a majority of the Preferred, it may not merge.",
        ),
        ("a majority of the Board", "Without the consent of {}, no dividend goes to Preferred."),
    ],
)
def test_the_vote_of_another_group_is_not_the_threshold(quote, block):
    assert threshold_status("majority", quote, block.format(quote)) is Status.needs_review


ALL_HOLDERS = list(DragHolder)
PREFERRED, COMMON = "preferred_majority", "common_majority"
OF_PREFERRED = "the holders of a majority of the Preferred Stock"
OF_COMMON = "the holders of a majority of the Common Stock"
NO_CARVE_OUT = " The Founders are also bound by this Section."


def trigger_status(holders, quote, block):
    return read(DA, block, trigger_holders=(holders, quote)).status


def drag_score(holders, quote, block):
    stated = {
        "trigger_holders": (holders, quote),
        "founder_carve_outs": (False, "The Founders are also bound"),
    }
    return score(DA, block + NO_CARVE_OUT, **stated)


@pytest.mark.parametrize(
    ("holders", "quote", "block", "points"),
    [
        (
            ["board"],
            "If the Board approves",
            "{} a sale of the Company, each holder of Preferred Stock and Common Stock shall sell "
            "its shares.",
            40,
        ),
        (
            ["board"],
            "If the Board approves a sale of the Company, each holder of Preferred Stock and "
            "Common Stock shall sell its shares",
            "{}.",
            40,
        ),
        (
            [PREFERRED],
            f"If {OF_PREFERRED} approve a sale of the Company",
            "{}, each holder of Common Stock shall sell its shares.",
            50,
        ),
        (
            [PREFERRED],
            f"If {OF_PREFERRED} approve a sale of the Company",
            "{}, whether or not the Board approves it, each holder shall sell its shares.",
            50,
        ),
        (
            [PREFERRED],
            f"If {OF_PREFERRED} (but not the Board) approve a sale of the Company",
            "{}, each holder shall sell its shares.",
            50,
        ),
        (
            ALL_HOLDERS,
            f"if the Board and {OF_PREFERRED} and of the Common Stock approve a Sale of the "
            "Company",
            "In addition, {}, then each Stockholder agrees to vote its shares for it.",
            20,
        ),
        (
            ALL_HOLDERS,
            f"(i) the Board; (ii) {OF_PREFERRED}; and (iii) {OF_COMMON} approve a merger or sale",
            "In the event that {} of the Company in writing, specifying that this Section 3 shall "
            "apply, then each Stockholder shall, if the sale requires stockholder approval, vote "
            "all shares in favor of it and take all actions reasonably requested by the Board.",
            20,
        ),
        (
            ALL_HOLDERS,
            "the Board of Directors, the holders of at least a majority of the outstanding shares "
            f"of Preferred Stock, voting as a separate class, and {OF_COMMON} approve",
            "In the event that {} a Sale of the Company, then each Stockholder hereby agrees: (a) "
            "to vote all Shares in favor of such Sale; (b) if it is a Stock Sale, to sell the same "
            "proportion of shares of Common Stock and Preferred Stock as is being sold; and (c) to "
            "refrain from exercising any dissenters' rights.",
            20,
        ),
        (
            ["board", PREFERRED],
            f"approved by the Board and by the vote or written consent of {OF_PREFERRED}",
            "Each Stockholder shall vote for any Sale of the Company {}.",
            40,
        ),
        (
            ["board", PREFERRED],
            f"may be forced by the Board and {OF_PREFERRED}",
            "A sale of the company {}.",
            40,
        ),
        (
            [PREFERRED],
            f"{OF_PREFERRED} approve",
            "If {} a sale of the Company, each holder shall sell its shares. The fees of the "
            "lawyers are paid by the Company, but only after the invoices are approved by the "
            "Board.",
            50,
        ),
        (
            ["board", PREFERRED],
            f"the Board and {OF_PREFERRED} approve",
            "If {}, in a written notice that names the buyer, the price, the closing date and the "
            "other main terms, a sale of the Company, each holder shall sell its shares.",
            40,
        ),
        (
            ["board"],
            "Drag-along is triggered by the Board",
            "{}.",
            40,
        ),
        (
            [PREFERRED],
            "the holders of at least 60% of the Common Stock issued or issuable upon conversion of "
            "the Preferred Stock",
            "If {} approve a sale of the Company, each other holder shall sell its shares.",
            50,
        ),
        (
            ["board", PREFERRED],
            f"the Board, by vote or written consent, and {OF_PREFERRED}",
            "If {} approve a merger or sale of the Company, each holder shall sell its shares.",
            40,
        ),
        (
            ALL_HOLDERS,
            "the Board and the holders of at least 85% of the outstanding shares of Common Stock "
            "and Preferred Stock",
            "If {}, voting together as a single class, approve a Sale of the Company, then each "
            "Holder agrees to sell.",
            20,
        ),
    ],
)
def test_the_groups_that_approve_the_sale_are_accepted(holders, quote, block, points):
    assert drag_score(holders, quote, block.format(quote)) == points


@pytest.mark.parametrize(
    ("holders", "quote", "block"),
    [
        (
            ALL_HOLDERS,
            "If the Board approves a sale of the Company, each holder of Preferred Stock and "
            "Common Stock shall sell its shares",
            "{}.",
        ),
        (
            [PREFERRED, COMMON],
            f"If {OF_PREFERRED} approve a sale of the Company, each holder of Common Stock",
            "{} shall sell its shares.",
        ),
        (
            ["board", PREFERRED],
            f"If {OF_PREFERRED} approve a sale of the Company, whether or not the Board approves",
            "{} it, each holder shall sell its shares.",
        ),
        (
            ["board", PREFERRED],
            f"If {OF_PREFERRED} (but not the Board) approve",
            "{} a sale of the Company, each holder shall sell its shares.",
        ),
        (
            [PREFERRED],
            "the holders of 10% of the Preferred Stock",
            "If {} approve a sale, it binds.",
        ),
        ([PREFERRED], "less than a majority of the Preferred", "If {} approve a sale, it binds."),
        ([PREFERRED], "any holder of Preferred Stock", "If {} approves a sale, all shall sell."),
        (
            ["board"],
            "the Board",
            "If {} and the holders of 10% of the Preferred Stock approve a sale, all shall sell.",
        ),
        (
            ["board"],
            "the Board",
            f"If {{}} and {OF_COMMON} approve the plan in writing, each holder is bound.",
        ),
        (
            ["board"],
            "the Board",
            "If {} and the Requisite Holders approve a sale, all holders shall sell.",
        ),
        (
            [PREFERRED],
            f"If {OF_PREFERRED} approve",
            "{} a sale of the Company, each holder shall sell its shares. The Board and "
            f"{OF_COMMON} must also approve the sale.",
        ),
        (
            [PREFERRED],
            OF_PREFERRED,
            "If {}, who hold their shares under the agreement that they signed with the Company at "
            "the first closing and who are listed in the first schedule to this agreement as it "
            f"may be amended from time to time, and {OF_COMMON} approve a sale, each holder shall "
            "sell its shares.",
        ),
        (
            ["board"],
            "the Board",
            f"If {{}} (provided that {OF_COMMON} also approve) approves a sale, all shall sell.",
        ),
        (["board"], "the Board", "If {} does not approve a sale of the Company, no one may sell."),
    ],
)
def test_groups_that_do_not_make_the_whole_approval_need_review(holders, quote, block):
    assert trigger_status(holders, quote, block.format(quote)) is Status.needs_review


@pytest.mark.parametrize(
    ("holders", "quote"),
    [
        (ALL_HOLDERS, f"the Board or {OF_PREFERRED} or {OF_COMMON}"),
        (ALL_HOLDERS, f"the Board, {OF_PREFERRED} or {OF_COMMON}"),
        (["board", PREFERRED], f"either the Board or {OF_PREFERRED}"),
        (["board", PREFERRED], f"the Board and/or {OF_PREFERRED}"),
        (["board", PREFERRED], f"the Board (or, after 2026, {OF_PREFERRED})"),
        (["board", PREFERRED], f"the Board approves a sale or {OF_PREFERRED}"),
        ([PREFERRED, COMMON], "the holders of a majority of the Preferred Stock or Common Stock"),
    ],
)
def test_groups_of_which_one_is_enough_need_review(holders, quote):
    block = f"If {quote} approve a sale of the Company, each holder shall sell its shares."
    assert trigger_status(holders, quote, block) is Status.needs_review


def test_groups_that_may_each_force_a_sale_in_its_own_sentence_need_review():
    quote = f"The Board may approve a sale. {OF_PREFERRED.capitalize()} may approve a sale"
    assert trigger_status(["board", PREFERRED], quote, f"{quote}.") is Status.needs_review


@pytest.mark.parametrize(
    ("value", "quote", "block"),
    [
        (True, "No Founder is exempt from this Section", "{}."),
        (True, "The Founders shall not be exempt from this Section", "{}."),
        (True, "exempt the Founders", "Nothing in this Section shall {}."),
        (True, "Founders are excluded", "None of the {} from this Section."),
        (True, "holder of Common Stock is exempt from this Section", "No {}."),
        (True, "The Founders do not receive different terms", "{}."),
        (True, "The holders of Common Stock are also bound by this Section", "{}."),
        (
            False,
            "The Founders are bound by this Section",
            "{}, except that the Founders shall not be required to sell vested shares.",
        ),
        (
            False,
            "The Founders are bound by this Section",
            "{}. The Founders shall not be required to sell their vested shares.",
        ),
        (
            False,
            "The Founders are bound by this Section",
            "{}. The holders of Common Stock are exempt from the escrow.",
        ),
        (False, "Founder shall be required to sell its shares", "No {}."),
    ],
)
def test_a_denied_or_partial_carve_out_is_not_misread(value, quote, block):
    extracted = read(DA, block.format(quote), founder_carve_outs=(value, quote))
    assert extracted.status is Status.needs_review


@pytest.mark.parametrize(
    ("value", "quote", "block"),
    [
        (True, "the Founders shall not be required to sell vested shares", "{}."),
        (
            True,
            "The Founders are bound by this Section, except that the Founders shall not be "
            "required to sell vested shares",
            "{}.",
        ),
        (True, "other than the Founders", "Each holder, {}, shall sell its shares."),
        (True, "No Founder shall be required to sell", "{} vested shares."),
        (True, "The holders of Common Stock are exempt from this Section", "{}."),
        (True, "The Founders shall sell on different terms", "{}."),
        (False, "No Founder is exempt from this Section", "{}."),
        (False, "The Founders shall not be exempt from this Section", "{}."),
        (False, "Nothing in this Section shall exempt the Founders", "{}."),
        (
            False,
            "The Founders are also bound by this Section",
            "{}. No holder shall be liable for more than it receives, except for its own fraud, "
            "and each holder of Common Stock shall receive the same amount per share.",
        ),
    ],
)
def test_clear_carve_out_wordings_are_accepted(value, quote, block):
    extracted = read(DA, block.format(quote), founder_carve_outs=(value, quote))
    assert extracted.status is Status.ok


@pytest.mark.parametrize(("carved_out", "points"), [(False, 20), (True, 10)])
def test_a_carve_out_changes_the_score(carved_out, points):
    quote = "No Founder is exempt from it" if not carved_out else "The Founders are exempt from it"
    who = f"the Board, {OF_PREFERRED} and {OF_COMMON} approve"
    block = f"If {who} a sale of the Company, each holder shall sell its shares. {quote}."
    stated = {"trigger_holders": (ALL_HOLDERS, who), "founder_carve_outs": (carved_out, quote)}
    assert score(DA, block, **stated) == points
