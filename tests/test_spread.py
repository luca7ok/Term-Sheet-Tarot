import struct
from itertools import permutations

import pytest
import yaml
from pydantic import ValidationError

from tarot.ontology.clauses import ClauseType
from tarot.schemas.forecast import QUANTILE_LEVELS, MarketPoint, QuantileForecast, QuarterForecast
from tarot.schemas.reading import ScoredClause
from tarot.schemas.scoring import RuleResult
from tarot.schemas.status import Status
from tarot.slice.cards import card_for
from tarot.slice.spread import FUTURE, draw_spread, load_future_rules

LP = ClauseType.liquidation_preference
AD = ClauseType.anti_dilution
BC = ClauseType.board_composition
DA = ClauseType.drag_along
PP = ClauseType.protective_provisions

URL = "https://example.com/synthetic"
MEDIAN = QUANTILE_LEVELS.index(0.5)


def quarter_name(index):
    return f"{2020 + index // 4}-Q{index % 4 + 1}"


def skewed(median):
    return tuple(
        median + (level - MEDIAN) * (1 if level <= MEDIAN else 10)
        for level in range(len(QUANTILE_LEVELS))
    )


def forecast(history, medians=(18.0, 19.0, 21.0, 22.0), series_id="down_round_share"):
    return QuantileForecast(
        series_id=series_id,
        unit="percent",
        history=tuple(
            MarketPoint(quarter=quarter_name(i), value=value, source_url=URL)
            for i, value in enumerate(history)
        ),
        quarters=tuple(
            QuarterForecast(
                quarter=quarter_name(len(history) + i), quantiles=skewed(m), seasonal_naive=m
            )
            for i, m in enumerate(medians)
        ),
        model="fake",
        model_revision="fake",
    )


FIFTEEN_OF_TWENTY_BELOW = forecast([10.0] * 15 + [30.0] * 5)


def future(**inputs):
    arguments = {"clauses": [], "patterns": [], "forecast": FIFTEEN_OF_TWENTY_BELOW} | inputs
    return draw_spread(**arguments).future


def test_a_forecast_above_15_of_20_past_quarters_scores_75():
    drawn = future()
    assert (drawn.score, drawn.quarters_below, drawn.quarters_counted) == (75, 15, 20)
    assert drawn.forecast == 20.0


def test_a_past_quarter_equal_to_the_forecast_is_not_counted_as_below_it():
    history = [10.0] * 14 + [19.999, 20.0] + [30.0] * 4
    drawn = future(forecast=forecast(history))
    assert drawn.forecast == 20.0
    assert (drawn.quarters_below, drawn.market_score, drawn.score) == (15, 75.0, 75)


def as_float32(value):
    return struct.unpack("f", struct.pack("f", value))[0]


@pytest.mark.parametrize(
    ("medians", "value"),
    [
        ((15.0, 15.4, 15.0, 15.4), 15.2),
        ((as_float32(17.1),) * 4, 17.1),
        ((as_float32(99.9),) * 4, 99.9),
    ],
)
def test_a_quarter_equal_to_the_forecast_in_the_data_is_not_below_it_after_float_noise(
    medians, value
):
    drawn = future(forecast=forecast([value] * 20, medians=medians))
    assert (drawn.forecast, drawn.quarters_below, drawn.score) == (value, 0, 0)


def test_a_quarter_one_unit_of_the_compared_precision_below_the_forecast_is_counted():
    drawn = future(
        forecast=forecast([17.0999, 17.1, 17.1001, 17.0999], medians=(as_float32(17.1),) * 4)
    )
    assert (drawn.forecast, drawn.quarters_below, drawn.score) == (17.1, 2, 50)


def test_the_forecast_is_the_mean_of_the_medians_of_the_next_4_quarters_only():
    history = [20.0, 20.4, 20.6, 21.0]
    drawn = future(forecast=forecast(history, medians=(10.0, 20.0, 21.0, 31.0, 1000.0)))
    assert drawn.forecast == 20.5
    assert drawn.forecast_quarters == ("2021-Q1", "2021-Q2", "2021-Q3", "2021-Q4")
    assert (drawn.quarters_below, drawn.score) == (2, 50)


@pytest.mark.parametrize(
    ("runway_months", "runway_score", "score"),
    [(12, 50.0, 63), (24, 0.0, 38), (0, 100.0, 88), (23, 100 / 24, 40), (30, 0.0, 38)],
)
def test_with_12_months_of_kpis_the_runway_score_is_averaged_and_rounded_half_up(
    runway_months, runway_score, score
):
    drawn = future(kpi_months=12, runway_months=runway_months)
    assert (drawn.market_score, drawn.runway_score, drawn.score) == (75.0, runway_score, score)
    assert (drawn.runway_months, drawn.market_only) == (runway_months, None)


def test_a_runway_beyond_the_24_month_horizon_scores_0():
    drawn = future(kpi_months=30, runway_months="beyond_horizon")
    assert (drawn.runway_months, drawn.runway_score, drawn.score) == ("beyond_horizon", 0.0, 38)


@pytest.mark.parametrize(
    ("kpi_months", "market_only"),
    [
        (None, "Market-only forecast (no KPI sheet)."),
        (0, "Market-only forecast (insufficient KPI history)."),
        (11, "Market-only forecast (insufficient KPI history)."),
        (12, "Market-only forecast (no runway forecast)."),
    ],
)
def test_without_a_runway_the_future_card_says_it_is_market_only(kpi_months, market_only):
    drawn = future(kpi_months=kpi_months)
    assert (drawn.market_only, drawn.runway_score, drawn.score) == (market_only, None, 75)


@pytest.mark.parametrize("kpi_months", [None, 0, 11])
def test_a_runway_without_12_months_of_kpis_is_refused(kpi_months):
    with pytest.raises(ValueError, match="^a runway needs 12 or more months of KPIs, not "):
        future(kpi_months=kpi_months, runway_months=12)


def test_without_a_forecast_the_future_position_is_insufficient_data():
    drawn = future(forecast=None, kpi_months=12, runway_months=6)
    assert (drawn.kind, drawn.label) == ("insufficient_data", "Insufficient data")
    assert drawn.reason == "there is no down_round_share forecast"


def test_a_forecast_of_fewer_than_4_quarters_is_insufficient_data():
    drawn = future(forecast=forecast([10.0] * 8, medians=(18.0, 19.0, 21.0)))
    assert (drawn.kind, drawn.reason) == (
        "insufficient_data",
        "the down_round_share forecast covers 3 of the 4 quarters needed",
    )


def test_a_forecast_of_another_series_is_refused():
    with pytest.raises(ValueError, match="^the Future card needs down_round_share, not other$"):
        future(forecast=forecast([10.0] * 8, series_id="other"))


def scored(clause_type, score=50, worse=False, status=Status.ok, number=1):
    fired = (("BASE", score - 1), ("DEVIATION", 1)) if worse else (("BASE", score),)
    result = RuleResult(
        score=score,
        fired=fired,
        base_rule_ids=("BASE",),
        deviations=("deviation",) if worse else (),
        worse_than_benchmark=worse,
        rules_version="test",
    )
    return ScoredClause(
        clause_id=f"d/{clause_type}/{number}",
        clause_type=clause_type,
        status=status,
        result=result if status is Status.ok else None,
    )


def spread(*clauses, patterns=()):
    return draw_spread(clauses, patterns, FIFTEEN_OF_TWENTY_BELOW)


def drawn_ids(result):
    return result.economics.clause_id, result.control.clause_id


def test_each_position_uses_the_highest_scoring_clause_of_its_domain():
    result = spread(scored(LP, 30), scored(AD, 60), scored(BC, 20), scored(DA, 70), scored(PP, 50))
    assert drawn_ids(result) == ("d/anti_dilution/1", "d/drag_along/1")
    assert (result.economics.score, result.economics.clause_type) == (60, AD)
    assert result.economics.card == card_for("economics", 60, worse_than_benchmark=False)
    assert result.control.card == card_for("control", 70, worse_than_benchmark=False)


def test_a_position_with_no_scored_clause_is_insufficient_data_without_a_card():
    result = spread(scored(BC, 80), scored(LP, status=Status.missing_evidence))
    assert result.economics.model_dump() == {
        "kind": "insufficient_data",
        "label": "Insufficient data",
        "reason": "no scored economics clause: d/liquidation_preference/1 is missing_evidence",
        "held": ("d/liquidation_preference/1",),
    }
    assert result.control.clause_id == "d/board_composition/1"


def test_a_domain_without_any_clause_is_insufficient_data():
    result = spread(scored(LP, 80))
    assert (result.control.kind, result.control.reason) == (
        "insufficient_data",
        "no control clause was found",
    )


def test_conflicting_and_unreviewed_clauses_are_never_drawn():
    held = [
        scored(LP, status=Status.conflict_detected),
        scored(AD, status=Status.needs_review),
        scored(BC, status=Status.conflict_detected),
        scored(DA, status=Status.needs_review, number=2),
    ]
    result = spread(*held, scored(DA, 0))
    assert result.economics.reason == (
        "no scored economics clause: d/anti_dilution/1 is needs_review;"
        " d/liquidation_preference/1 is conflict_detected"
    )
    assert (result.control.clause_id, result.control.score) == ("d/drag_along/1", 0)


def test_a_card_lists_the_clauses_of_its_domain_that_were_held_back():
    clauses = [
        scored(LP, status=Status.conflict_detected),
        scored(AD, 10),
        scored(LP, status=Status.needs_review, number=2),
        scored(BC, 40),
        scored(DA, 90, status=Status.missing_evidence),
        scored(PP, 30),
    ]
    spreads = {spread(*order).model_dump_json() for order in permutations(clauses)}
    assert len(spreads) == 1
    result = spread(*clauses)
    assert (result.economics.clause_id, result.economics.held) == (
        "d/anti_dilution/1",
        ("d/liquidation_preference/1", "d/liquidation_preference/2"),
    )
    assert (result.control.clause_id, result.control.held) == (
        "d/board_composition/1",
        ("d/drag_along/1",),
    )


def test_a_card_without_held_clauses_lists_none_and_never_the_drawn_one():
    result = spread(scored(LP, 70), scored(AD, 20), scored(BC, 40))
    assert result.economics.held == result.control.held == ()


def test_clauses_that_no_pattern_was_tested_on_are_listed_beside_the_patterns():
    result = draw_spread([], ["high_multiple"], None, not_checked=["c3", "c1"])
    assert (result.patterns, result.not_checked) == (("high_multiple",), ("c1", "c3"))
    assert draw_spread([], [], None).not_checked == ()


@pytest.mark.parametrize(
    ("clauses", "economics", "control"),
    [
        ([scored(AD, 50), scored(LP, 50)], "d/liquidation_preference/1", None),
        ([scored(PP, 50), scored(DA, 50), scored(BC, 50)], None, "d/board_composition/1"),
        ([scored(PP, 50), scored(DA, 50)], None, "d/drag_along/1"),
        ([scored(LP, 50, number=2), scored(LP, 50, number=1)], "d/liquidation_preference/1", None),
    ],
)
def test_ties_go_to_the_documented_order_whatever_the_input_order(clauses, economics, control):
    for order in permutations(clauses):
        result = spread(*order)
        drawn = [getattr(result, d) for d in ("economics", "control")]
        ids = tuple(getattr(position, "clause_id", None) for position in drawn)
        assert ids == (economics, control)


def test_input_order_does_not_change_the_spread():
    clauses = [scored(LP, 40), scored(AD, 40, worse=True, number=2), scored(DA, 90), scored(PP, 90)]
    patterns = ["high_multiple", "drag_without_common"]
    spreads = {
        spread(*order, patterns=list(reversed(patterns)) if i % 2 else patterns).model_dump_json()
        for i, order in enumerate(permutations(clauses))
    }
    assert len(spreads) == 1


@pytest.mark.parametrize("score", range(101))
@pytest.mark.parametrize("worse", [False, True])
def test_every_card_is_the_card_for_its_score(score, worse):
    result = draw_spread(
        [scored(LP, score, worse), scored(BC, score, worse)],
        [],
        forecast([0.0] * score + [100.0] * (100 - score), medians=(50.0,) * 4),
    )
    assert result.economics.card == card_for("economics", score, worse)
    assert result.control.card == card_for("control", score, worse)
    assert result.future.score == score
    assert result.future.card == card_for("future", score, worse_than_benchmark=False)


def test_matched_patterns_are_listed_and_change_no_score():
    clauses = [scored(LP, 30), scored(DA, 20)]
    plain = spread(*clauses)
    flagged = spread(*clauses, patterns=["participating_uncapped", "drag_without_common"])
    assert flagged.patterns == ("drag_without_common", "participating_uncapped")
    assert plain.patterns == ()
    assert flagged.model_dump(exclude={"patterns"}) == plain.model_dump(exclude={"patterns"})


def test_the_future_constants_are_a_draft_in_their_own_file():
    assert FUTURE.model_dump() == {
        "version": "0.1-draft",
        "series_id": "down_round_share",
        "forecast_quarters": 4,
        "min_kpi_months": 12,
        "runway_horizon_months": 24,
        "compare_decimals": 4,
    }
    assert draw_spread([], [], None).future_rules_version == "0.1-draft"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"min_kpi_months": 6}, "min_kpi_months must be 12, the threshold of a KPI sheet"),
        ({"forecast_quarters": 0}, "greater than or equal to 1"),
        ({"runway_horizon_months": "24"}, "valid integer"),
        ({"compare_decimals": -1}, "greater than or equal to 0"),
    ],
)
def test_bad_future_constants_are_refused(tmp_path, change, message):
    path = tmp_path / "future_card.yaml"
    path.write_text(yaml.safe_dump(FUTURE.model_dump() | change))
    with pytest.raises(ValidationError, match=message):
        load_future_rules(path)


@pytest.mark.parametrize("status", list(Status))
def test_a_clause_has_a_rule_result_only_when_it_is_ok(status):
    result = scored(LP).result
    with pytest.raises(ValidationError, match="if and only if its status is ok"):
        ScoredClause(
            clause_id="c1",
            clause_type=LP,
            status=status,
            result=None if status is Status.ok else result,
        )
