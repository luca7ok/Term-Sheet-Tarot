from decimal import ROUND_UP, Decimal, Inexact, localcontext
from fractions import Fraction

import pytest
from test_extraction_schema import ATTRIBUTES, build, conflict, without

from tarot.simulation.payout import simulate_payout

INVESTED = Decimal(4_000_000)
OWNERSHIP = Decimal("0.2")
TWO_THIRDS = Decimal("0.666667")


def test_spec_example_against_the_benchmark():
    result = simulate_payout(build(), Decimal(10_000_000), INVESTED, OWNERSHIP)
    assert result.exit_value == 10_000_000
    assert result.payouts == {"Series A": 6_800_000, "common": 3_200_000}
    assert result.benchmark_payouts == {"Series A": 4_000_000, "common": 6_000_000}
    assert result.difference == {"Series A": 2_800_000, "common": -2_800_000}


def pay(clause, exit_value, invested=INVESTED, ownership=OWNERSHIP):
    return simulate_payout(clause, Decimal(exit_value), invested, ownership)


@pytest.mark.parametrize(
    "exit_value, series, benchmark",
    [
        (0, 0, 0),
        (1, 1, 1),
        (4_000_000, 4_000_000, 4_000_000),
        (4_000_001, 4_000_001, 4_000_000),
        pytest.param(6_000_000, 6_000_000, 4_000_000, id="preference-takes-everything"),
        (6_000_005, 6_000_001, 4_000_000),
        pytest.param(20_000_000, 8_800_000, 4_000_000, id="benchmark-starts-converting"),
        (20_000_005, 8_800_001, 4_000_001),
        (35_999_995, 11_999_999, 7_199_999),
        pytest.param(36_000_000, 12_000_000, 7_200_000, id="cap-reached"),
        (36_000_005, 12_000_000, 7_200_001),
        pytest.param(60_000_000, 12_000_000, 12_000_000, id="converting-equals-cap"),
        (60_000_005, 12_000_001, 12_000_001),
        (70_000_000, 14_000_000, 14_000_000),
    ],
)
def test_capped_participation_turning_points(exit_value, series, benchmark):
    result = pay(build(), exit_value)
    assert result.payouts == {"Series A": series, "common": exit_value - series}
    assert result.benchmark_payouts == {"Series A": benchmark, "common": exit_value - benchmark}


def clause_with(multiple, participating, cap=None, **overrides):
    terms = {"multiple": multiple, "participating": participating}
    if cap is not None:
        terms["participation_cap_multiple"] = cap
    kept = without("multiple", "participating", "participation_cap_multiple")
    return build(attributes=kept | terms, **overrides)


@pytest.mark.parametrize(
    "multiple, exit_value, series",
    [
        (1.0, 3_999_999, 3_999_999),
        (1.0, 10_000_000, 4_000_000),
        (1.0, 20_000_000, 4_000_000),
        (1.0, 20_000_005, 4_000_001),
        (2.0, 7_999_999, 7_999_999),
        (2.0, 10_000_000, 8_000_000),
        (2.0, 40_000_000, 8_000_000),
        (2.0, 40_000_005, 8_000_001),
    ],
)
def test_non_participating_takes_the_larger_of_preference_and_conversion(
    multiple, exit_value, series
):
    result = pay(clause_with(multiple, False), exit_value)
    assert result.payouts == {"Series A": series, "common": exit_value - series}


def test_participation_without_a_cap_never_stops():
    assert pay(clause_with(1.0, True), 100_000_000).payouts["Series A"] == 23_200_000


@pytest.mark.parametrize(
    "exit_value, series",
    [(3_000_000, 3_000_000), (10_000_000, 4_000_000), (20_000_005, 4_000_001)],
)
def test_a_cap_below_the_multiple_limits_the_preference_too(exit_value, series):
    assert pay(clause_with(2.0, True, cap=1.0), exit_value).payouts["Series A"] == series


@pytest.mark.parametrize(
    "participating, exit_value, invested, series, common",
    [
        (False, "100.01", "0", "66.673366", "33.336634"),
        (True, "100.01", "10", "70.006696", "30.003304"),
        (False, "0.000001", "0", "0", "0.000001"),
        (False, "999999999999999.999999", "0", "666666999999999.999999", "333333000000000"),
    ],
)
def test_series_rounds_down_and_common_takes_the_remainder(
    participating, exit_value, invested, series, common
):
    result = pay(clause_with(1.0, participating), exit_value, Decimal(invested), TWO_THIRDS)
    assert result.payouts == {"Series A": Decimal(series), "common": Decimal(common)}


def test_a_fractional_preference_and_benchmark_round_down():
    unit = Decimal("0.000001")
    result = pay(clause_with(1.5, False), "10", unit, Decimal(0))
    assert result.payouts == {"Series A": unit, "common": Decimal("9.999999")}
    benchmark = pay(clause_with(1.5, False), "100.01", Decimal(0), TWO_THIRDS).benchmark_payouts
    assert benchmark == {"Series A": Decimal("66.673366"), "common": Decimal("33.336634")}


def test_a_long_preference_is_not_rounded_before_the_payout():
    multiple = 5**21 / 10**14
    invested = Decimal(5**20) / 10**6
    common_share = Decimal(2**41) / 10**13
    preference_digits = len(str(5**21 * 5**20))
    assert preference_digits == 29
    result = pay(clause_with(multiple, True), 10**9, invested, ownership=1 - common_share)
    preference_kept_from_common = 10**8
    assert result.payouts["Series A"] == Decimal("780097674.4448") + preference_kept_from_common


def test_result_ignores_the_callers_decimal_context():
    with localcontext(prec=3, rounding=ROUND_UP) as context:
        context.traps[Inexact] = True
        result = pay(clause_with(1.0, True), "100.01", Decimal(10), TWO_THIRDS)
        assert context.prec == 3
    assert result.payouts == {"Series A": Decimal("70.006696"), "common": Decimal("30.003304")}
    assert result.difference == {"Series A": Decimal("3.33333"), "common": Decimal("-3.33333")}


@pytest.mark.parametrize(
    "message, clause",
    [
        ("clause status must be ok, not needs_review", {"status": "needs_review"}),
        (
            "clause status must be ok, not missing_evidence",
            {"status": "missing_evidence", "attributes": {}},
        ),
        (
            "clause status must be ok, not conflict_detected",
            {
                "status": "conflict_detected",
                "attributes": without("multiple"),
                "conflicts": [conflict()],
            },
        ),
        ("multiple is not stated", {"attributes": without("multiple")}),
        ("participating is not stated", {"attributes": without("participating")}),
        (
            "cumulative dividends need an accrued amount, which is not an input",
            {"attributes": ATTRIBUTES | {"dividends_included": "cumulative"}},
        ),
    ],
)
def test_a_clause_that_cannot_be_priced_raises(message, clause):
    with pytest.raises(ValueError, match=f"^{message}$"):
        pay(build(**clause), 10_000_000)


@pytest.mark.parametrize("dividends", ["none", "declared_unpaid_only"])
def test_dividends_without_accrual_do_not_block_the_payout(dividends):
    clause = build(attributes=ATTRIBUTES | {"dividends_included": dividends})
    assert pay(clause, 10_000_000).payouts["Series A"] == 6_800_000


@pytest.mark.parametrize("series, key", [("Series B", "Series B"), (None, "preferred")])
def test_payouts_are_keyed_by_the_stated_series(series, key):
    result = pay(build(series=series), 10_000_000)
    for amounts in (result.payouts, result.benchmark_payouts, result.difference):
        assert list(amounts) == [key, "common"]


@pytest.mark.parametrize("series", ["", "  ", "common", " Common "])
def test_a_blank_or_common_series_name_raises(series):
    with pytest.raises(ValueError, match=f"series name {series!r} must not be blank or common"):
        pay(build(series=series), 10_000_000)


@pytest.mark.parametrize(
    "field, value, message",
    [
        ("exit_value", Decimal("-0.000001"), "greater than or equal to 0"),
        ("exit_value", Decimal("1000000000000000.000001"), "less than or equal to 10+"),
        ("exit_value", Decimal("1.0000001"), "no more than 6 decimal places"),
        ("exit_value", Decimal("NaN"), "finite number"),
        ("exit_value", 10_000_000.0, "instance of Decimal"),
        ("invested", Decimal("-0.000001"), "greater than or equal to 0"),
        ("invested", Decimal("1000000000000000.000001"), "less than or equal to 10+"),
        ("invested", 4_000_000.0, "instance of Decimal"),
        ("ownership", Decimal("-0.000001"), "greater than or equal to 0"),
        ("ownership", Decimal("1.000001"), "less than or equal to 1"),
        ("ownership", Decimal("NaN"), "finite number"),
        ("ownership", 0.2, "instance of Decimal"),
    ],
)
def test_an_invalid_amount_raises_and_names_the_field(field, value, message):
    deal = {"exit_value": Decimal(10_000_000), "invested": INVESTED, "ownership": OWNERSHIP}
    with pytest.raises(ValueError, match=rf"1 validation error.*\n{field}\n.*{message}"):
        simulate_payout(build(), **deal | {field: value})


@pytest.mark.parametrize("ownership, series", [(0, 4_000_000), (1, 10_000_000)])
def test_ownership_bounds_are_inclusive(ownership, series):
    result = pay(clause_with(1.0, False), 10_000_000, ownership=Decimal(ownership))
    assert result.payouts == {"Series A": series, "common": 10_000_000 - series}


@pytest.mark.parametrize("ownership", ["0", "0.2", "0.3333333333333333333333333333", "1"])
@pytest.mark.parametrize(
    "terms", [(1.0, False), (1.5, False), (1.0, True), (1.5, True, 3.0), (1.1, True, 1.7)]
)
def test_payouts_conserve_the_exit_value_across_a_grid(terms, ownership):
    clause = clause_with(*terms)
    for step in range(0, 80):
        exit_value = step * Decimal("1000003.333333")
        result = pay(clause, exit_value, ownership=Decimal(ownership))
        for amounts in (result.payouts, result.benchmark_payouts):
            assert sum(map(Fraction, amounts.values())) == Fraction(exit_value)
            assert min(amounts.values()) >= 0


@pytest.mark.parametrize(
    "exit_value, invested, ownership",
    [
        ("0", "4000000", "0.2"),
        pytest.param("6000000", "4000000", "0.2", id="common-gets-nothing"),
        pytest.param("60000000", "4000000", "0.2", id="no-difference-from-benchmark"),
        ("-0", "4000000", "0.2"),
        ("10000000", "-0", "0"),
        ("10000000", "0", "-0"),
    ],
)
def test_nothing_is_never_reported_as_minus_zero(exit_value, invested, ownership):
    result = pay(build(), exit_value, Decimal(invested), Decimal(ownership))
    groups = (result.payouts, result.benchmark_payouts, result.difference)
    amounts = [result.exit_value, *(amount for group in groups for amount in group.values())]
    assert Decimal(0) in amounts
    assert not [amount for amount in amounts if amount.is_zero() and amount.is_signed()]
