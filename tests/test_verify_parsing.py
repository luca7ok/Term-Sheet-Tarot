import pytest
from test_verify_checks import (
    CAP,
    CARD,
    DIVIDENDS,
    DOCUMENT,
    EXIT,
    GAIN_A,
    LOSS_COMMON,
    MULTIPLE,
    PAID_A,
    PAID_COMMON,
    PARTICIPATING,
    PLAIN,
    PRICE,
    SENIORITY,
    SHEET,
    attribute,
    checks,
    make_sheet,
    payout,
    rule,
    verify,
)

BASE, MULT, PART = rule("LP-BASE"), rule("LP-MULT"), rule("LP-PART")
CAP_RULE = rule("LP-CAP")
UNCAPPED = {"participation_cap_multiple": None}


@pytest.mark.parametrize(
    "value, written",
    [
        (1.5, "1.50 times"),
        (1.5, "150%"),
        (1.5, "１.５x"),
        (1.5, "1½x"),
        (1.5, "1 1/2x"),
        (1.5, "one and a half times"),
        (1.5, "one point five times"),
        (0.5, "½x"),
        (0.5, "50 per cent"),
        (2.0, "two times"),
        (2.0, "twice"),
        (2.0, "twofold"),
        (25.0, "twenty-five"),
        (100.0, "one hundred"),
        (2.8e6, "2,800,000"),
        (2.8e6, "2.8 million"),
        (2.8e6, "2.8m"),
        (2.8e6, "0.0028bn"),
        (2.8e6, "2800k"),
    ],
)
def test_a_number_has_the_same_value_however_it_is_written(value, written):
    claim = (f"The multiple is {written}.", MULTIPLE)
    assert checks(claim, sheet=make_sheet(multiple=value, payout=False)) == []
    assert "number" in checks(claim, sheet=make_sheet(multiple=value + 1, payout=False))


@pytest.mark.parametrize(
    "extra",
    ["2", "two times", "doubled", "a third", "zero", "a dozen", "a million", "½", "1.5 million"]
    + ["1.5%", "-1.5", "minus 1.5", "1.5.2", "1,5", "1.5e3", "9" * 400, "tw\u200bo"]
    + ["s\u0131x", "5 m\u0131ll\u0131on", "S\u0130X"],
)
def test_an_ungrounded_number_cannot_be_hidden_by_its_spelling(extra):
    assert set(checks((f"The multiple is 1.5x and {extra}.", MULTIPLE))) == {"number"}


@pytest.mark.parametrize(
    "written, partly_read_as",
    [("one point ten", 2.0), ("one point ten", 1.0), ("twenty point twenty", 20.0)]
    + [("one point one ten", 1.2), ("ten point twenty-five", 10.0)],
)
def test_a_decimal_word_above_nine_is_refused(written, partly_read_as):
    sheet = make_sheet(multiple=partly_read_as, payout=False)
    assert checks((f"The multiple is {written} times.", MULTIPLE), sheet=sheet) == ["number"]


@pytest.mark.parametrize("figure", ["-2,800,000", "-$2,800,000", "$-2,800,000", "−2,800,000"])
def test_a_signed_number_must_have_the_right_sign(figure):
    assert checks((f"The difference for common is {figure}.", LOSS_COMMON)) == []
    assert checks((f"The difference for Series A is {figure}.", GAIN_A)) == ["number"]


@pytest.mark.parametrize("dash", ["-", "–"])
def test_a_dash_before_a_number_is_punctuation(dash):
    assert checks((f"Common receives this {dash} $3,200,000.", PAID_COMMON)) == []


@pytest.mark.parametrize("words", ["someone", "tenant", "The holder is paid first and"])
def test_a_word_that_contains_a_number_word_is_not_a_number(words):
    assert checks((f"{words} has a multiple of 1.5x.", MULTIPLE)) == []


def test_an_amount_in_compound_words_is_refused_with_a_hint_to_use_digits():
    failures = verify(("Series A receives six million eight hundred thousand.", PAID_A)).failures
    assert {failure.check for failure in failures} == {"number"}
    assert "(write amounts in digits)" in failures[0].message


@pytest.mark.parametrize("text", ["9" * 5000 + "x multiple", "score 5 " * 5000])
def test_an_overlong_claim_fails_without_being_parsed(text):
    [failure] = verify((text, MULT)).failures
    assert failure.check == "evidence"
    assert "longer than 1000 characters" in failure.message
    assert len(failure.message) < 1100


@pytest.mark.parametrize(
    "text, source",
    [
        ("The score rises 15 points.", MULT),
        ("The multiple of 1.5x raises the score 15 points.", MULT),
        ("This raises the score by 15 to 50.", MULT),
        ("The increase means a score of 50.", MULT),
        ("The rule contributes 15.", MULT),
        ("Points: 15.", MULT),
        ("The clause has a total of 50 points.", BASE),
        ("The risk score is 50 out of 100.", BASE),
        ("The card has rank 5.", BASE),
        ("The score drops 5 points.", CAP_RULE),
        ("This subtracts 5.", CAP_RULE),
        ("The rule takes -5 points.", CAP_RULE),
        ("The 3x cap deducts an additional 5 points.", CAP_RULE),
        ("The holder gets 1.5x the original issue price.", MULTIPLE),
        ("The multiple of the original issue price is 1.5x.", MULTIPLE),
        ("The original issue price is $2.00.", PRICE),
        ("It takes at most 3x.", CAP),
        ("It cannot receive more than 3x.", CAP),
    ],
)
def test_a_number_in_its_own_role_passes(text, source):
    assert checks((text, source)) == []


@pytest.mark.parametrize(
    "text, source",
    [
        ("The score comes to 15.", MULT),
        ("Risk score: 15.", MULT),
        ("The score (15) is moderate.", MULT),
        ("This raises the score by 50.", MULT),
        ("This is worth 50 extra points.", MULT),
        ("This is a 50-point rule.", MULT),
        ("The multiple is 15x.", MULT),
        ("The multiple is 5.", MULT),
        ("This adds 15 out of 100 points.", MULT),
        ("The risk score is 50 out of 90.", BASE),
        ("The risk score is 20 out of 100.", BASE),
        ("The multiple is 3x.", CAP_RULE),
        ("The multiple is 3x.", CAP),
        ("It has a 1.5X CAP.", MULTIPLE),
        ("The cap is $2.00.", PRICE),
        ("The card is a 20 in Pentacles.", PART),
        ("The card is a reversed 20.", PART),
        ("The 5 of Pentacles adds 99 points.", MULT),
    ],
)
def test_a_number_in_the_role_of_another_fails(text, source):
    assert checks((text, source)) == ["number"]


@pytest.mark.parametrize(
    "quoted",
    [
        '"1.5 times the Original Issue Price of $2.00"',
        "“1.5 times the Original Issue Price of $2.00.”",
        "'1.5 times the Original'",
        '"Series A"',
    ],
)
def test_a_verbatim_quote_or_a_quoted_name_passes(quoted):
    assert checks((f"The holders' multiple isn't unclear, it is 1.5x: {quoted}", MULTIPLE)) == []


@pytest.mark.parametrize(
    "quoted",
    [
        '"1.5 times the original issue price"',
        '"shall participate with the common stock"',
        '"1.5 times the Original Issue Price',
        "'owed to creditors.",
        '""',
        "‘owed to creditors’",
        "«owed to creditors»",
        "„owed to creditors‟",
        "`owed to creditors`",
    ],
)
def test_an_altered_foreign_or_unclosed_quote_fails(quoted):
    assert checks((f"The multiple is 1.5x: {quoted}", MULTIPLE)) == ["evidence"]


def test_a_figure_cannot_hide_in_a_quote():
    assert checks(('The multiple is 1.5x and the price is "$2.00".', MULTIPLE)) == ["number"]
    whole = 'The multiple is "1.5 times the Original Issue Price of $2.00".'
    assert checks((whole, MULTIPLE)) == ["evidence"]


def test_a_quote_matches_across_a_line_break_in_the_document():
    evidence = SHEET.clause.evidence["multiple"]
    wrapped = evidence.quote.replace("times the", "times\nthe")
    moved = {"multiple": evidence.model_copy(update={"quote": wrapped})}
    clause = SHEET.clause.model_copy(update={"evidence": SHEET.clause.evidence | moved})
    sheet = SHEET.model_copy(update={"clause": clause})
    document = DOCUMENT.replace(evidence.quote, wrapped)
    for quoted in (evidence.quote, "1.5 times the Original"):
        claim = (f'The multiple is 1.5x: "{quoted}".', MULTIPLE)
        assert checks(claim, sheet=sheet, document=document) == []


@pytest.mark.parametrize(
    "series, written",
    [
        ("Series A", "SERIES A"),
        ("Series A–1", "Series A–1"),
        ("Series A-1\nPreferred", "Series A-1 Preferred"),
        ("Series A Preferred Stock", "Series A Preferred"),
        ("Series 999", "The preferred stock"),
    ],
)
def test_a_holder_is_recognised_however_its_name_is_written(series, written):
    sheet = make_sheet(series=series)
    assert checks((f"{written} receives $6,800,000.", payout("payouts", series)), sheet=sheet) == []
    common = (f"{written} receives $3,200,000, the common share.", PAID_COMMON)
    assert checks(common, sheet=sheet) == ["evidence"]
    assert checks((f"{written} receives $10,000,000.", EXIT), sheet=sheet) == ["evidence"]


@pytest.mark.parametrize("written", ["Series A-1", "SERIES A-1", "Series A-1 Preferred"])
def test_the_number_in_a_shortened_series_name_is_not_a_figure(written):
    sheet = make_sheet(series="Series A-1 Preferred Stock")
    paid = payout("payouts", "Series A-1 Preferred Stock")
    assert checks((f"{written} receives $6,800,000.", paid), sheet=sheet) == []
    assert checks((f"{written} receives $6,800,000, or 1.", paid), sheet=sheet) == ["number"]


@pytest.mark.parametrize(
    "series", ["SERIES B", "series B", "Series B1", "Series A-1", "Series seed"]
)
def test_an_unknown_series_fails(series):
    assert "evidence" in checks((f"{series} has a 1.5x multiple.", MULTIPLE))


@pytest.mark.parametrize(
    "series, text, source",
    [
        ("Series A Preferred with a 10x multiple", "The multiple is 1.5x for {}.", MULTIPLE),
        ("Series A: you must sign, 900% return", "{} has a 1.5x multiple.", MULTIPLE),
        ("Series A Participating Preferred", "{} is generous.", PARTICIPATING),
    ],
)
def test_document_text_in_a_series_name_cannot_enter_a_claim(series, text, source):
    assert "evidence" in checks((text.format(series), source), sheet=make_sheet(series=series))


def test_a_series_name_that_is_only_a_number_does_not_hide_that_number():
    claim = ("The multiple is 1.5x, or 7x.", MULTIPLE)
    assert checks(claim, sheet=make_sheet(series="7x")) == ["number"]


PARTICIPATION_WORDING = {
    True: ["is participating", "is a double-dip", "is not non-participating"]
    + ["is not only participating"],
    False: ["is NON-PARTICIPATING", "is non‑participating", "doesn’t participate"]
    + ["is not a participating preferred", "is no longer participating", "is a single-dip"]
    + ["does not in fact participate", "comes without participation"],
}
SENIORITY_WORDING = {
    "senior_to_common": ["is senior to the common stock", "is paid before common stock"]
    + ["is senior to common but not preferred"],
    "senior_to_prior_preferred": ["ranks ahead of all other preferred stock"]
    + ["is senior to all other series", "is paid before earlier series of preferred stock"],
    "pari_passu_with_preferred": ["and its holders rank pari passu", "ranks equally"]
    + ["is on parity"],
    "junior_to_prior_preferred": ["is junior to the prior preferred", "ranks behind the others"]
    + ["is paid after earlier series of preferred stock"],
}
DIVIDEND_WORDING = {
    "none": ["No dividends are included", "Dividends are excluded", "Dividends are not paid"]
    + ["Declared but unpaid dividends are excluded"],
    "declared_unpaid_only": ["Declared but unpaid dividends are included"],
    "cumulative": ["Dividends are cumulative", "Dividends accrue"],
}


@pytest.mark.parametrize(
    "name, subject, wording, fixed",
    [
        ("participating", "The stock ", PARTICIPATION_WORDING, UNCAPPED),
        ("seniority", "The stock ", SENIORITY_WORDING, {}),
        ("dividends_included", "", DIVIDEND_WORDING, {"payout": False}),
    ],
)
def test_wording_must_match_the_stated_term(name, subject, wording, fixed):
    for stated in wording:
        sheet = make_sheet(**fixed, **{name: stated})
        for value, phrases in wording.items():
            for phrase in phrases:
                found = checks((f"{subject}{phrase}.", attribute(name)), sheet=sheet)
                assert found == ([] if value == stated else ["polarity"]), (stated, phrase)


@pytest.mark.parametrize(
    "text",
    ["Dividends are non-cumulative.", "No cumulative dividends are included."]
    + ["Cumulative dividends are not included."],
)
def test_denying_cumulative_dividends_is_true_for_any_other_kind(text):
    for stated in DIVIDEND_WORDING:
        sheet = make_sheet(dividends_included=stated, payout=False)
        expected = ["polarity"] if stated == "cumulative" else []
        assert checks((text, DIVIDENDS), sheet=sheet) == expected


@pytest.mark.parametrize("phrase", ["is not senior to common", "isn't pari passu", "is not junior"])
def test_a_denied_seniority_fails_whatever_the_document_says(phrase):
    assert "polarity" in checks((f"The stock {phrase}.", SENIORITY))


@pytest.mark.parametrize(
    "text, when_capped, when_not_found",
    [
        ("Participation is capped.", [], ["polarity"]),
        ("Participation is uncapped.", ["polarity"], ["polarity"]),
        ("It is not in any way capped.", ["polarity"], ["polarity"]),
        ("There is no participation cap.", ["polarity"], ["polarity"]),
        ("No cap on participation was found.", ["polarity"], []),
        ("A cap was not found.", ["polarity"], []),
        ("It does not state a participation cap.", ["polarity"], []),
    ],
)
def test_a_cap_is_never_denied_only_reported_as_not_found(text, when_capped, when_not_found):
    assert checks((text, PARTICIPATING)) == when_capped
    assert checks((text, PARTICIPATING), sheet=make_sheet(**UNCAPPED)) == when_not_found


def test_no_dividends_found_is_true_only_when_none_are_stated():
    claim = ("LP-PART: no dividends were found.", PART)
    assert checks(claim, sheet=make_sheet(dividends_included=None)) == []
    assert checks(claim) == ["polarity"]


@pytest.mark.parametrize(
    "text, source",
    [
        ("The stock is not only fairly priced but ranks on parity.", SENIORITY),
        ("The price is not low and participating is stated.", PARTICIPATING),
        ("It is not only participating but capped at 3x.", CAP),
    ],
)
def test_a_negation_of_something_else_does_not_flip_the_term(text, source):
    assert checks((text, source)) == []


def test_a_negated_term_does_not_deny_the_number_after_it():
    claim = ("It is not participating with a 1x multiple.", MULTIPLE)
    assert checks(claim, sheet=make_sheet(**PLAIN)) == []


@pytest.mark.parametrize(
    "stated, text",
    [
        ("junior_to_prior_preferred", "The prior preferred ranks behind it."),
        ("senior_to_prior_preferred", "The prior preferred ranks ahead of the other preferred."),
    ],
)
def test_the_seniority_of_another_class_is_not_the_seniority_of_this_one(stated, text):
    assert checks((text, SENIORITY), sheet=make_sheet(seniority=stated)) == ["evidence"]


@pytest.mark.parametrize("bound", ["less than", "lower than", "at most", "above"])
def test_a_bound_is_not_the_stated_number(bound):
    assert checks((f"The multiple is {bound} 1.5x.", MULTIPLE)) == ["polarity"]


def test_a_payout_difference_must_have_its_direction():
    for name, source, true, false in (
        ("Series A", GAIN_A, "more", "less"),
        ("common", LOSS_COMMON, "less", "more"),
    ):
        text = f"The {name} holders receive $2,800,000 {{}} than under the benchmark."
        assert checks((text.format(true), source)) == []
        assert checks((text.format(false), source)) == ["polarity"]


def test_a_zero_difference_needs_no_direction():
    for text in ("is 0", "is $0 more", "is $0 less"):
        claim = (f"The difference for common {text}.", LOSS_COMMON)
        assert checks(claim, sheet=make_sheet(**PLAIN)) == []


def test_a_rule_worth_no_points_needs_no_direction():
    result = SHEET.rule_result
    zero = result.model_copy(update={"fired": (*result.fired, ("LP-ZERO", 0))})
    sheet = SHEET.model_copy(update={"rule_result": zero})
    assert checks(("This is worth 0 points.", rule("LP-ZERO")), sheet=sheet) == []


@pytest.mark.parametrize(
    "words, true_for",
    [
        ("are worse than", {"worse"}),
        ("are not really worse than", {"equal", "better"}),
        ("are better than", {"better"}),
        ("are not better than", {"worse", "equal"}),
        ("are in line with", {"equal"}),
        ("are not in line with", {"worse", "better"}),
        ("differ from", {"worse", "better"}),
        ("do not differ from", {"equal"}),
    ],
)
def test_a_comparison_with_the_benchmark_must_match_the_rule_result(words, true_for):
    sheets = {
        "worse": SHEET,
        "equal": make_sheet(**PLAIN),
        "better": make_sheet(**PLAIN | {"multiple": 0.5}),
    }
    for case, sheet in sheets.items():
        found = checks((f"The terms {words} the benchmark.", BASE), sheet=sheet)
        assert found == ([] if case in true_for else ["polarity"]), case


@pytest.mark.parametrize(
    "text",
    ["The card is the Five of Pentacles (reversed).", "The reversed card is five of pentacles."]
    + ["The card has rank 5 in the suit of Pentacles.", "The card shows a pentacle."]
    + ["The card is inverted.", "The card is reversed, not upright."],
)
def test_the_drawn_card_passes_however_it_is_written(text):
    assert checks((text, BASE)) == []


@pytest.mark.parametrize(
    "text",
    ["The suit is coins.", "The card is the 20 of the Pentacles.", "The card is the King."]
    + ["It is the twenty-five of Pentacles.", "The card is Death.", "The card is the tower."]
    + ["The card shows the wheel of fortune.", "The card isn't reversed."]
    + ["The card is never reversed.", "The card is not actually reversed."],
)
def test_another_card_fails_however_it_is_written(text):
    assert checks((text, BASE)) == ["card"]


def test_an_inverted_card_is_not_upright():
    sheet = make_sheet(card=CARD | {"orientation": "upright"})
    assert checks(("The card is upside down.", BASE), sheet=sheet) == ["card"]
