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
