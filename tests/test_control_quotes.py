import pytest
from test_locate import Document
from test_rules_control import AD, BC, extract, locate, quoted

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
        "Should the revenue of the Company fall, the conversion price adjusts on a full ratchet "
        "basis.",
        "The Company refuses to grant full ratchet protection.",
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
        "If additional shares of Common Stock are issued for less than the conversion price, the "
        "conversion price adjusts on a full ratchet basis.",
        "If the Corporation shall issue, on or after the date upon which any shares of Series B "
        "Preferred were first issued, any Additional Stock for less than the conversion price, "
        "the conversion price adjusts on a full ratchet basis.",
        "If at any time or from time to time after the Original Issuance Date, the Corporation "
        "shall issue Additional Shares (other than upon a stock split) for a consideration, if any "
        "received, below the conversion price (determined, in the case of rights, options or "
        "warrants, without regard to later adjustments), the conversion price adjusts on a full "
        "ratchet basis, provided that for purposes of this section all options count as "
        "exercised.",
        "If a later round is priced below the conversion price, the conversion price adjusts on a "
        "full ratchet basis.",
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


PREFERRED_TWO = "The holders of Preferred Stock elect two directors."


def seat_block(first, second=COMMON_ONE):
    return f"{first} {second} {INDEPENDENT_ONE}"


def seats_of(investor, common=(1, "Common Stock elect one director")):
    return board_reply(investor, common, (1, "one independent director"))


@pytest.mark.parametrize(
    ("block", "reply"),
    [
        (
            "The holders of Preferred Stock shall elect three directors and the holders of Common "
            f"Stock shall elect one director. {INDEPENDENT_ONE}",
            seats_of(
                (3, "Preferred Stock shall elect three directors"),
                (3, "three directors and the holders of Common Stock shall elect"),
            ),
        ),
        (
            "One director shall be elected by the holders of Series A Preferred. Three directors "
            f"shall be elected by the holders of Common Stock. {INDEPENDENT_ONE}",
            seats_of(
                (3, "Series A Preferred. Three directors shall be elected"),
                (3, "Three directors shall be elected by the holders of Common Stock"),
            ),
        ),
        (
            "One director shall be elected by the holders of Series A Preferred, three directors "
            f"shall be elected by the holders of Common Stock. {INDEPENDENT_ONE}",
            seats_of(
                (3, "elected by the holders of Series A Preferred, three directors"),
                (3, "three directors shall be elected by the holders of Common Stock"),
            ),
        ),
        (
            f"{PREFERRED_TWO} {COMMON_ONE} One director is independent. Two directors live "
            "in Ohio.",
            board_reply(
                (2, "Preferred Stock elect two directors"),
                (1, "Common Stock elect one director"),
                (2, "independent. Two directors"),
            ),
        ),
    ],
)
def test_a_quote_across_two_statements_needs_review(block, reply):
    assert_held(BC, block, reply)


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        (
            "The Board shall have five directors, including those elected by the holders of "
            "Preferred Stock.",
            "five directors, including those elected by the holders of Preferred Stock",
        ),
        (
            "Five directors, a majority of whom are elected by the holders of Preferred Stock.",
            "Five directors, a majority of whom are elected by the holders of Preferred Stock",
        ),
        (
            "Five directors, some of whom are elected by the holders of Preferred Stock.",
            "Five directors, some of whom are elected by the holders of Preferred Stock",
        ),
        (
            "The holders of Preferred Stock elect a majority of the five directors.",
            "Preferred Stock elect a majority of the five directors",
        ),
        (
            "A majority of five directors is elected by the holders of Preferred Stock.",
            "five directors is elected by the holders of Preferred Stock",
        ),
    ],
)
def test_the_board_size_is_not_a_seat_count(sentence, quote):
    assert_held(BC, seat_block(sentence), seats_of((5, quote)))


def test_the_board_size_is_not_an_independent_seat_count():
    block = f"{PREFERRED_TWO} {COMMON_ONE} Five directors, a majority of whom are independent."
    reply = seats_of((2, "Preferred Stock elect two directors"))
    reply["independent_seats"] = quoted(5, "Five directors, a majority of whom are independent")
    assert_held(BC, block, reply)


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        (
            "Two directors shall be elected by the holders of a majority of the Preferred Stock.",
            "Two directors shall be elected by the holders of a majority of the Preferred Stock",
        ),
        (
            "Two members of the Board, each of whom shall be elected by the holders of Preferred "
            "Stock.",
            "Two members of the Board, each of whom shall be elected by the holders of Preferred",
        ),
        (
            "The holders of Preferred Stock, exclusively and as a separate class, shall be "
            "entitled to elect to the Board two (2) directors.",
            "Preferred Stock, exclusively and as a separate class, shall be entitled to elect to "
            "the Board two (2) directors",
        ),
        (
            "The holders of Preferred Stock have the right to designate two directors.",
            "holders of Preferred Stock have the right to designate two directors",
        ),
        (
            "Two directors to be nominated and elected by the holders of Preferred Stock.",
            "Two directors to be nominated and elected by the holders of Preferred Stock",
        ),
    ],
)
def test_common_wording_of_a_seat_count_is_scored(sentence, quote):
    assert_scored(BC, seat_block(sentence), seats_of((2, quote)), 20)


@pytest.mark.parametrize(
    ("sentence", "value", "quote"),
    [
        (
            "The holders of Preferred Stock shall not be entitled to elect three directors.",
            3,
            "Preferred Stock shall not be entitled to elect three directors",
        ),
        (
            "In no event shall the holders of Preferred Stock elect three directors.",
            3,
            "Preferred Stock elect three directors",
        ),
        (
            "Three directors shall never be elected by the holders of Preferred Stock.",
            3,
            "Three directors shall never be elected by the holders of Preferred Stock",
        ),
        *(
            (
                f"The holders of Preferred Stock elect {words} directors.",
                2,
                f"Preferred Stock elect {words} directors",
            )
            for words in (
                "more than two",
                "fewer than two",
                "less than two",
                "as many as two",
                "all but two",
                "not to exceed two",
                "a maximum of two",
                "two or more",
                "two (3)",
            )
        ),
        (
            "The holders of Preferred Stock elect two (3) directors.",
            3,
            "Preferred Stock elect two (3) directors",
        ),
        (
            "The holders of Preferred Stock elect two directors or more.",
            2,
            "Preferred Stock elect two directors",
        ),
        (
            "The holders of Preferred Stock elect two directors at most.",
            2,
            "Preferred Stock elect two directors",
        ),
        (
            "No Preferred Stock director may be removed without cause.",
            0,
            "No Preferred Stock director",
        ),
    ],
)
def test_a_negated_or_open_ended_seat_count_needs_review(sentence, value, quote):
    assert_held(BC, seat_block(sentence), seats_of((value, quote)))


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        ("No common director may be removed without cause.", "No common director"),
        ("No common director may be removed without cause.", "No common director may be removed"),
        ("No common director has been elected yet.", "No common director"),
        ("No common directors shall be elected without consent.", "No common directors"),
    ],
)
def test_a_rule_about_common_directors_does_not_state_zero_seats(sentence, quote):
    block = seat_block("The holders of Preferred Stock elect three directors.", sentence)
    assert_held(BC, block, seats_of((3, "Preferred Stock elect three directors"), (0, quote)))


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        ("There are no common directors.", "no common directors"),
        (
            "No directors shall be elected by the holders of Common Stock.",
            "No directors shall be elected by the holders of Common Stock",
        ),
        (
            "The holders of Common Stock have no right to elect directors.",
            "Common Stock have no right to elect directors",
        ),
    ],
)
def test_a_clear_statement_of_zero_common_seats_is_scored(sentence, quote):
    block = seat_block("The holders of Preferred Stock elect three directors.", sentence)
    reply = seats_of((3, "Preferred Stock elect three directors"), (0, quote))
    assert_scored(BC, block, reply, 45)


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        (
            "The holders of Common Stock and any other class of voting stock, voting together as a "
            "single class, shall elect two directors.",
            "Common Stock and any other class of voting stock, voting together as a single class, "
            "shall elect two directors",
        ),
        (
            "Two directors shall be elected by the holders of Common Stock, voting with the "
            "holders of Preferred Stock as a single class.",
            "Two directors shall be elected by the holders of Common Stock",
        ),
        (
            "Two directors shall be elected by the holders of Common Stock and Preferred Stock, "
            "voting together as a single class.",
            "Two directors shall be elected by the holders of Common Stock",
        ),
        (
            "The holders of Preferred Stock, the holders of Common Stock, voting together as a "
            "single class, shall elect two directors.",
            "Common Stock, voting together as a single class, shall elect two directors",
        ),
        (
            "The holders of Common Stock shall elect two directors, voting together with all other "
            "stockholders.",
            "Common Stock shall elect two directors",
        ),
    ],
)
def test_jointly_elected_seats_are_not_common_seats(sentence, quote):
    reply = seats_of((2, "Preferred Stock elect two directors"), (2, quote))
    assert_held(BC, seat_block(PREFERRED_TWO, sentence), reply)


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        (
            "Two directors shall be elected by the holders of Preferred Stock and any other class "
            "of voting stock.",
            "Two directors shall be elected by the holders of Preferred Stock",
        ),
        (
            "The holders of Preferred Stock, voting together with the holders of the Corporation's "
            "Common Stock, elect two directors.",
            "Preferred Stock, voting together with the holders of the Corporation's Common Stock, "
            "elect two directors",
        ),
    ],
)
def test_jointly_elected_seats_are_not_investor_seats(sentence, quote):
    assert_held(BC, seat_block(sentence), seats_of((2, quote)))


@pytest.mark.parametrize(
    ("investor", "common"),
    [
        (
            "holders of Preferred Stock, voting together as a single class, elect two directors",
            "holders of Common Stock, voting as a single class, elect two directors",
        ),
        (
            "holders of Series A Preferred and any other series of Preferred Stock, voting "
            "together as a single class, elect two directors",
            "holders of Common Stock, voting separately and not together with any other class, "
            "elect two directors",
        ),
    ],
)
@pytest.mark.parametrize("joined", [". The ", ", and the "])
def test_a_class_that_votes_alone_is_scored(investor, common, joined):
    block = f"The {investor}{joined}{common}. {INDEPENDENT_ONE}"
    assert_scored(BC, block, seats_of((2, investor), (2, common)), 20)


THREE_ONE = "The holders of Preferred Stock elect three directors. " + COMMON_ONE


def three_one(independent=(1, "one independent director")):
    reply = seats_of((3, "Preferred Stock elect three directors"))
    return reply | {"independent_seats": quoted(*independent)}


@pytest.mark.parametrize(
    "block",
    [
        (
            f"The Board has six directors. {THREE_ONE} One director shall be the Chief Executive "
            f"Officer. {INDEPENDENT_ONE}"
        ),
        (f"The Board has six directors. {THREE_ONE} {INDEPENDENT_ONE}"),
        (f"The Board has four directors. {THREE_ONE} {INDEPENDENT_ONE}"),
        (f"The authorized number of directors shall be six (6). {THREE_ONE} {INDEPENDENT_ONE}"),
        (f"The Corporation has a six-member board. {THREE_ONE} {INDEPENDENT_ONE}"),
        (f"The Board shall consist of five (6) directors. {THREE_ONE} {INDEPENDENT_ONE}"),
        (f"{THREE_ONE} One director shall be the Chief Executive Officer. {INDEPENDENT_ONE}"),
        (f"{THREE_ONE} The Chief Executive Officer shall be a director. {INDEPENDENT_ONE}"),
        (f"{THREE_ONE} One seat shall be held by the founders. {INDEPENDENT_ONE}"),
        (f"{THREE_ONE} The founders may appoint an additional director. {INDEPENDENT_ONE}"),
        (
            f"{THREE_ONE} {INDEPENDENT_ONE} Two directors shall be elected by all stockholders "
            "voting together."
        ),
        (
            f"{THREE_ONE} The Common designates one independent director. The Preferred approves "
            "one independent director."
        ),
        "Three directors elected by the holders of Preferred Stock, one director elected by the "
        "holders of Common Stock, the Company's Chief Executive Officer, and one independent "
        "director.",
    ],
)
def test_a_seat_that_the_counts_do_not_cover_needs_review(block):
    reply = three_one()
    if "Three directors elected by" in block:
        reply |= seats_of(
            (3, "Three directors elected by the holders of Preferred Stock"),
            (1, "one director elected by the holders of Common Stock"),
        )
    assert_held(BC, block, reply)


@pytest.mark.parametrize(
    "size",
    [
        "The Board shall have five directors.",
        "The Board of Directors of the Corporation shall consist of five (5) members.",
        "The authorized number of directors shall be five.",
        "The size of the Board shall be set at five (5) directors.",
        "Five directors shall constitute the entire Board.",
        "The Board shall consist of not more than nine directors.",
    ],
)
@pytest.mark.parametrize("first", [True, False])
def test_a_board_size_that_equals_the_counts_is_scored(size, first):
    seats = f"{THREE_ONE} {INDEPENDENT_ONE}"
    assert_scored(BC, f"{size} {seats}" if first else f"{seats} {size}", three_one(), 45)


@pytest.mark.parametrize(
    "extra",
    [
        "Any one or more directors may be removed with cause.",
        "A quorum of three directors is required.",
        "Three directors shall constitute a quorum.",
        "A meeting may be called by any two directors.",
        "The approval of two directors is required for a loan.",
        "Each director has one vote and serves for one year.",
        "The audit committee shall have two members.",
        "If one director resigns, the holders who elected that director fill the vacancy.",
        "Such three directors shall serve until their successors are elected.",
        "The Chief Executive Officer reports to the Board of Directors.",
        "The Chief Executive Officer shall attend each meeting of the Board.",
        "The directors shall be divided into three classes.",
    ],
)
def test_a_number_that_is_not_a_seat_is_ignored(extra):
    assert_scored(BC, f"{THREE_ONE} {INDEPENDENT_ONE} {extra}", three_one(), 45)


def test_a_chief_executive_who_holds_a_counted_seat_is_covered():
    block = (
        "The Board has four directors. The holders of Preferred Stock elect two directors. The "
        "holders of Common Stock elect one director, who shall be the Chief Executive Officer. "
        + INDEPENDENT_ONE
    )
    assert_scored(BC, block, seats_of((2, "Preferred Stock elect two directors")), 20)


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        (
            "There are two directors who are not independent.",
            "two directors who are not independent",
        ),
        ("There are two non-independent directors.", "two non-independent directors"),
        ("Two directors need not be independent.", "Two directors need not be independent"),
        (
            "The audit committee shall include at all times two independent directors.",
            "two independent directors",
        ),
        (
            "Two independent directors shall serve on the audit committee.",
            "Two independent directors",
        ),
        (
            "The nominating committee has two members, both independent.",
            "two members, both independent",
        ),
    ],
)
def test_a_seat_that_is_not_an_independent_board_seat_needs_review(sentence, quote):
    assert_held(BC, f"{THREE_ONE} {sentence}", three_one((2, quote)))


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        (
            "One independent director shall be elected, who shall chair the audit committee.",
            "One independent director",
        ),
        (
            "There is one director who is independent and is not an employee.",
            "one director who is independent",
        ),
        (
            "One independent director shall be elected by all stockholders voting together as a "
            "single class.",
            "One independent director",
        ),
    ],
)
def test_common_wording_of_an_independent_seat_is_scored(sentence, quote):
    assert_scored(BC, f"{THREE_ONE} {sentence}", three_one((1, quote)), 45)


def test_a_committee_seat_is_not_an_investor_seat():
    sentence = "The holders of Preferred Stock may appoint two members of each committee."
    quote = "Preferred Stock may appoint two members"
    assert_held(BC, seat_block(sentence), seats_of((2, quote)))


def test_an_investor_director_who_serves_on_a_committee_is_scored():
    sentence = "The holders of Preferred Stock elect two directors, one of whom sits on each "
    quote = "Preferred Stock elect two directors"
    assert_scored(BC, seat_block(sentence + "committee."), seats_of((2, quote)), 20)


def test_a_seat_that_the_model_leaves_out_needs_review():
    block = seat_block(PREFERRED_TWO)
    reply = {"investor_seats": quoted(2, "Preferred Stock elect two directors")}
    extracted, requests = extract(BC, block, reply)
    assert extracted.status is Status.needs_review
    assert extracted.attributes.investor_seats == 2
    assert "a seat that no count covers" in requests[1]["messages"][-1]["content"]


SECTION = "Section {} Election of Directors. "
FIRST = SECTION.format("4.6") + "{} elect two directors. {} " + INDEPENDENT_ONE
OTHER = SECTION.format("4.7") + "{} elect two directors."
COMMON_TWO = "The holders of Common Stock elect two directors."
A, B = "Holders of Series A Preferred", "Holders of Series B Preferred"
ANY = "Holders of Preferred Stock"


def two_sections(tmp_path, one, two, names=(None, None), second=OTHER, value=2):
    stated = second.removeprefix(SECTION.format("4.7")).removesuffix(".").format(two)
    replies = {
        "Section 4.6": seats_of(
            (2, f"{one} elect two directors"), (2, "Common Stock elect two directors")
        ),
        "Section 4.7": {"investor_seats": quoted(value, stated)},
    }
    for reply, name in zip(replies.values(), names, strict=True):
        reply |= {"series": name} if name else {}
    found, _ = locate(tmp_path, BC, replies, FIRST.format(one, COMMON_TWO), second.format(two))
    return found


@pytest.mark.parametrize(
    ("one", "two", "names", "clauses"),
    [
        (A, B, ("Series A Preferred", "Series B Preferred"), 2),
        (A, B, (None, None), 1),
        (A, B, ("Series A Preferred", None), 2),
        (ANY, ANY, (None, None), 1),
        (A, ANY, (None, None), 1),
        (A, "Holders of Series A and B Preferred", (None, None), 1),
        (A, "Holders of Series A-1 Preferred", (None, None), 1),
    ],
)
def test_seats_of_another_series_in_another_section_hold_every_clause(
    tmp_path, one, two, names, clauses
):
    found = two_sections(tmp_path, one, two, names)
    assert [clause.status for clause in found] == [Status.needs_review] * clauses
    for clause in found:
        with pytest.raises(RuleError, match="status 'needs_review'"):
            score_clause(clause, rules_for(BC))


def test_seats_of_two_series_that_differ_are_not_a_conflict_to_choose_from(tmp_path):
    second = SECTION.format("4.7") + "{} elect three directors."
    (found,) = two_sections(tmp_path, A, B, second=second, value=3)
    assert found.status is Status.needs_review
    assert found.attributes.investor_seats is None


def test_seats_that_differ_without_a_series_name_stay_a_conflict(tmp_path):
    second = SECTION.format("4.7") + "{} elect three directors."
    (found,) = two_sections(tmp_path, ANY, ANY, second=second, value=3)
    assert found.status is Status.conflict_detected
    assert [value for value, _ in found.conflicts[0].pairs] == [2, 3]


def test_unclear_seats_in_another_section_hold_every_clause(tmp_path):
    second = SECTION.format("4.7") + "{} elect up to two directors."
    found = two_sections(
        tmp_path, A, B, ("Series A Preferred", "Series B Preferred"), second=second
    )
    assert [clause.status for clause in found] == [Status.needs_review] * 2


@pytest.mark.parametrize("names", [(None, None), ("Series A Preferred", "Series A Preferred")])
def test_the_same_series_in_two_sections_is_scored_once(tmp_path, names):
    (found,) = two_sections(tmp_path, A, A, names)
    assert found.status is Status.ok
    assert score_clause(found, rules_for(BC)).score == 20


def test_each_type_is_asked_for_with_its_own_prompt():
    for clause_type, words in ((AD, "anti-dilution protection"), (BC, "board composition")):
        _, (request,) = extract(clause_type, "Each share has one vote.", {})
        system = request["messages"][0]["content"]
        assert system.startswith(f"Extract the {words} stated in the <span-")


@pytest.mark.parametrize(
    ("clause_type", "query"),
    [
        (AD, "How is the conversion price of the preferred stock adjusted for a dilutive issue?"),
        (BC, "How many directors does each class of stock elect?"),
    ],
)
def test_a_missing_heading_is_searched_with_the_question_of_its_type(
    tmp_path, monkeypatch, clause_type, query
):
    searched = []
    embed = Document._embed

    def recorded(document, texts):
        searched.extend(texts)
        return embed(document, texts)

    monkeypatch.setattr(Document, "_embed", recorded)
    locate(tmp_path, clause_type, {}, "Section 4.9 Voting. Each share has one vote.")
    assert searched[-1].endswith(query)
