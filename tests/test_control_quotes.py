import pytest
from test_rules_control import AD, BC, extract, quoted

from tarot.schemas.status import Status
from tarot.slice.rules import RuleError, rules_for, score_clause

NO_PAY_TO_PLAY = "No pay-to-play applies."
NO_PLAY = {"pay_to_play": quoted(False, "No pay-to-play")}
RATCHET = "full_ratchet"
BROAD = "broad_based_weighted_average"
SEATS = ("investor_seats", "common_seats", "independent_seats")
COMMON_ONE = "The holders of Common Stock elect one director."
INDEPENDENT_ONE = "There is one independent director."


def method(value, quote):
    return {"method": quoted(value, quote), **NO_PLAY}


def board_reply(*seats):
    return {name: quoted(*seat) for name, seat in zip(SEATS, seats, strict=True)}


def assert_held(clause_type, block, reply):
    extracted, _ = extract(clause_type, block, reply)
    assert extracted.status is Status.needs_review
    with pytest.raises(RuleError, match="status 'needs_review'"):
        score_clause(extracted, rules_for(clause_type))


def assert_scored(clause_type, block, reply, score):
    extracted, _ = extract(clause_type, block, reply)
    assert extracted.status is Status.ok
    assert score_clause(extracted, rules_for(clause_type)).score == score


@pytest.mark.parametrize(
    ("clause_type", "block", "reply"),
    [
        (
            AD,
            "In lieu\nof full ratchet protection, the conversion price follows the formula below. "
            + NO_PAY_TO_PLAY,
            method(RATCHET, "full ratchet"),
        ),
        (
            AD,
            "The conversion price first adjusts on a full\nratchet basis, then on a broad-based "
            "weighted average basis. " + NO_PAY_TO_PLAY,
            method(BROAD, "broad-based weighted average"),
        ),
        (
            AD,
            "The conversion price first adjusts on a full\u2011ratchet basis, then on a "
            "broad-based weighted average basis. " + NO_PAY_TO_PLAY,
            method(BROAD, "broad-based weighted average"),
        ),
        (
            AD,
            "The conversion price first adjusts on a full-\nratchet basis, then on a broad-based "
            "weighted average basis. " + NO_PAY_TO_PLAY,
            method(BROAD, "broad-based weighted average"),
        ),
        (
            BC,
            "The holders of Preferred Stock elect two directors. The holders of Common Stock "
            "elect two directors. There is one independent director. Two directors shall be "
            "elected\nby the holders of Series B Preferred.",
            board_reply(
                (2, "Preferred Stock elect two directors"),
                (2, "Common Stock elect two directors"),
                (1, "one independent director"),
            ),
        ),
    ],
)
def test_a_line_break_or_special_hyphen_does_not_hide_a_limit(clause_type, block, reply):
    assert_held(clause_type, block, reply)


def test_a_clear_statement_with_line_breaks_and_special_hyphens_is_scored():
    ratchet = "The conversion price adjusts on a full\u2011ratchet\nbasis. No pay\u2011to\u2011play"
    reply = {
        "method": quoted(RATCHET, "full\u2011ratchet\nbasis"),
        "pay_to_play": quoted(False, "No pay\u2011to\u2011play"),
    }
    assert_scored(AD, f"{ratchet}\napplies.", reply, 45)
    board = (
        "The holders of Preferred\nStock elect two\ndirectors. The holders of Common Stock\nelect "
        "two directors. There is one\nindependent director."
    )
    seats = board_reply(
        (2, "Preferred\nStock elect two\ndirectors"),
        (2, "Common Stock\nelect two directors"),
        (1, "one\nindependent director"),
    )
    assert_scored(BC, board, seats, 20)


BROAD_BASIS = "The conversion price adjusts on a broad-based weighted average basis. "
RATCHET_BASIS = "The conversion price adjusts on a full ratchet basis. "


@pytest.mark.parametrize(
    ("block", "value", "quote"),
    [
        (
            BROAD_BASIS + "During the first 18 months the adjustment is on a full ratchet basis. ",
            BROAD,
            "broad-based weighted average",
        ),
        (
            BROAD_BASIS + "During the first 18 months the adjustment is on a ratchet basis. ",
            BROAD,
            "broad-based weighted average",
        ),
        (
            RATCHET_BASIS + "After 18 months the adjustment is on a weighted average basis. ",
            RATCHET,
            "full ratchet",
        ),
        (
            RATCHET_BASIS + "After 18 months the adjustment is on a narrow-based basis. ",
            RATCHET,
            "full ratchet",
        ),
    ],
)
def test_a_second_method_in_another_sentence_needs_review(block, value, quote):
    assert_held(AD, block + NO_PAY_TO_PLAY, method(value, quote))


def test_a_method_that_the_block_repeats_is_scored():
    block = BROAD_BASIS + "The broad-based weighted average formula is below. " + NO_PAY_TO_PLAY
    reply = method(BROAD, "adjusts on a broad-based weighted average basis")
    assert_scored(AD, block, reply, 20)


@pytest.mark.parametrize(
    "sentence",
    [
        "The Series A Preferred shall not under any circumstances be entitled to full ratchet "
        "protection.",
        "Neither the Series A Preferred nor any other class of stock of the Corporation has full "
        "ratchet protection.",
        "The full ratchet protection described in the term sheet is not part of this charter.",
        "If the Company misses the milestone, the conversion price adjusts on a full ratchet "
        "basis.",
        "In the event the Corporation breaches this agreement, the conversion price adjusts on a "
        "full ratchet basis.",
        "The conversion price adjusts on a full ratchet basis if the holders of a majority of the "
        "Preferred Stock so request.",
        "If the Corporation issues shares below the conversion price after a missed milestone, "
        "the conversion price adjusts on a full ratchet basis.",
        "Upon a change of control, the conversion price adjusts on a full ratchet basis.",
        "During the first 18 months, the conversion price adjusts on a full ratchet basis.",
        "Provided that the Company has a positive cash flow, the conversion price adjusts on a "
        "full ratchet basis.",
        "The conversion price adjusts on a full ratchet basis, subject to the approval of the "
        "holders of Common Stock.",
    ],
)
def test_a_negated_or_conditional_method_needs_review(sentence):
    assert_held(AD, f"{sentence} {NO_PAY_TO_PLAY}", method(RATCHET, "full ratchet"))


@pytest.mark.parametrize(
    "sentence",
    [
        "If the Company issues shares below the conversion price, the conversion price adjusts on "
        "a full ratchet basis.",
        "In the event the Corporation shall at any time after the Series A Original Issue Date "
        "issue Additional Shares of Common Stock (including Additional Shares of Common Stock "
        "deemed to be issued pursuant to Section 4.4.3), without consideration or for a "
        "consideration per share less than the Conversion Price in effect immediately prior to "
        "such issue, then the Conversion Price shall be reduced, concurrently with such issue, on "
        "a full ratchet basis.",
        "In the event that the Company issues additional securities at a purchase price less than "
        "the current conversion price, such conversion price shall be adjusted on a full ratchet "
        "basis.",
        "If and whenever on or after the Original Issue Date the Company issues or sells, or is "
        "deemed to have issued or sold, any shares for no consideration or for less than the "
        "conversion price, the conversion price is reduced on a full ratchet basis.",
        "Upon any dilutive issuance, the conversion price shall be reduced on "
        "a full ratchet basis.",
        "The Series A Preferred has full ratchet protection, subject to customary exceptions.",
        "The Series A Preferred has full ratchet protection, except for shares issued to "
        "employees.",
        "So long as any Series A Preferred remains outstanding, the conversion price adjusts on a "
        "full ratchet basis.",
        "The conversion price adjusts on a full ratchet basis, counting all shares issuable upon "
        "exercise of options, whether or not vested.",
        "The Series A Preferred has full ratchet protection with no pay-to-play provision.",
    ],
)
def test_standard_wording_of_the_dilutive_issue_is_scored(sentence):
    assert_scored(AD, f"{sentence} {NO_PAY_TO_PLAY}", method(RATCHET, "full ratchet"), 45)


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        ("There shall not be any pay-to-play provision.", "pay-to-play provision"),
        ("Pay-to-play: No.", "Pay-to-play"),
        ("Pay-to-play provisions are not included.", "Pay-to-play provisions"),
        ("Holders shall not participate in any pay-to-play provision.", "pay-to-play provision"),
        ("If the Company misses the milestone, a pay-to-play applies.", "a pay-to-play applies"),
    ],
)
def test_a_negated_or_conditional_pay_to_play_needs_review(sentence, quote):
    reply = {"method": quoted(RATCHET, "full ratchet"), "pay_to_play": quoted(True, quote)}
    assert_held(AD, RATCHET_BASIS + sentence, reply)


@pytest.mark.parametrize(
    "sentence",
    [
        "A pay-to-play provision applies.",
        "A pay-to-play provision applies: a holder that does not buy its share of a later round "
        "loses this protection.",
        "If a holder does not purchase its pro rata share, the pay-to-play provision converts its "
        "shares to Common Stock.",
        "Under the pay-to-play provision, any investor that fails to participate in the next "
        "round shall not be entitled to this protection.",
    ],
)
def test_standard_wording_of_a_pay_to_play_is_scored(sentence):
    quote = "pay-to-play provision"
    reply = {"method": quoted(RATCHET, "full ratchet"), "pay_to_play": quoted(True, quote)}
    assert_scored(AD, RATCHET_BASIS + sentence, reply, 40)


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        ("The pay-to-play shall not apply to Major Investors.", "pay-to-play shall not apply"),
        (
            "The pay-to-play shall not apply to Major Investors.",
            "The pay-to-play shall not apply to Major Investors",
        ),
        ("No pay-to-play applies to any holder holding 5% or more.", "No pay-to-play"),
        ("No pay-to-play applies to investors holding 5% or more.", "No pay-to-play"),
        ("No pay-to-play applies before the second closing.", "No pay-to-play"),
        ("No pay-to-play applies, other than the one in the voting agreement.", "No pay-to-play"),
        (
            "If the Company has raised less than ten million dollars in the aggregate from its "
            "existing and new investors, no pay-to-play applies.",
            "no pay-to-play",
        ),
    ],
)
def test_a_limited_denial_of_pay_to_play_needs_review(sentence, quote):
    reply = {"method": quoted(RATCHET, "full ratchet"), "pay_to_play": quoted(False, quote)}
    assert_held(AD, RATCHET_BASIS + sentence, reply)


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        ("No pay-to-play provision applies to the Preferred Stock.", "No pay-to-play provision"),
        ("No pay-to-play applies to any holder.", "No pay-to-play"),
        (
            "The Series A Preferred is not subject to any pay-to-play.",
            "not subject to any pay-to-play",
        ),
        ("Pay-to-play: none.", "Pay-to-play: none"),
    ],
)
def test_a_denial_of_pay_to_play_for_all_holders_is_scored(sentence, quote):
    reply = {"method": quoted(RATCHET, "full ratchet"), "pay_to_play": quoted(False, quote)}
    assert_scored(AD, RATCHET_BASIS + sentence, reply, 45)


@pytest.mark.parametrize(
    "block",
    [
        "There is no anti-dilution protection other than a full ratchet adjustment.",
        "There is no anti-dilution protection other than the price adjustment described below.",
        "There shall be no anti-dilution adjustment as a result of the issuance of Exempted "
        "Securities. Any other dilutive issue adjusts the price on a full ratchet basis.",
        "There shall be no anti-dilution adjustment. Any other dilutive issue adjusts the price "
        "on a weighted average basis.",
        "There shall be no anti-dilution adjustment as a result of the issuance of Exempted "
        "Securities.",
        "No anti-dilution protection applies to the holders of Series B Preferred.",
        "No anti-dilution protection is provided beyond the adjustment in the charter.",
    ],
)
def test_no_protection_with_an_exception_needs_review(block):
    quote = "o anti-dilution " + ("protection" if "protection" in block else "adjustment")
    reply = method("none", ("n" if "no anti" in block else "N") + quote)
    assert_held(AD, f"{block} {NO_PAY_TO_PLAY}", reply)


@pytest.mark.parametrize(
    "block",
    [
        "The Series A Preferred has no anti-dilution protection.",
        "There shall be no anti-dilution protection of any kind.",
        "The charter provides no anti-dilution protection whatsoever.",
        "The Series A Preferred has no anti-dilution protection and no pay-to-play provision.",
        "There is no anti-dilution protection; pay-to-play: none.",
        "There shall be no anti-dilution protection granted.",
    ],
)
def test_no_protection_at_all_is_scored(block):
    reply = method("none", "no anti-dilution protection")
    assert_scored(AD, f"{block} {NO_PAY_TO_PLAY}", reply, 10)


def test_no_protection_with_a_pay_to_play_is_scored():
    block = "No anti-dilution protection applies, and a pay-to-play provision applies."
    reply = {
        "method": quoted("none", "No anti-dilution protection applies"),
        "pay_to_play": quoted(True, "a pay-to-play provision applies"),
    }
    assert_scored(AD, block, reply, 5)
