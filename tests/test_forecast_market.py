import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from test_mcp_server import call, make_deps, refusal
from test_slice import ONE_X, ONE_X_REPLY, FilingWithFakeModel

from tarot import traces
from tarot.forecasting import market
from tarot.forecasting.market import (
    MODEL_REVISION,
    SOURCES,
    MarketDataError,
    forecast_market,
    load_market_series,
    seasonal_naive,
    timestral_forecaster,
)
from tarot.schemas.forecast import QUANTILE_LEVELS, QuarterForecast

FIXTURE = Path(__file__).parent / "fixtures/market_sources.csv"
HEADER = "series_id,quarter,value,unit,source_url"
URL = "https://example.com/synthetic"


def fake_model(values, horizon):
    return [[values[-1] + step + level for level in QUANTILE_LEVELS] for step in range(horizon)]


def write(tmp_path, *rows, header=HEADER):
    path = tmp_path / "sources.csv"
    path.write_text("\n".join((header, *rows)) + "\n")
    return path


def row(quarter="2025-Q1", value="17.5", unit="percent", url=URL, series="down_round_share"):
    return f"{series},{quarter},{value},{unit},{url}"


def rejected(path):
    with pytest.raises(MarketDataError) as caught:
        load_market_series(path)
    return [(error.row, error.column) for error in caught.value.errors]


def test_the_fixture_has_two_series_of_24_quarters():
    series = load_market_series(FIXTURE)
    assert {name: (s.unit, len(s.points)) for name, s in series.items()} == {
        "median_pre_money_series_a": ("usd_millions", 24),
        "down_round_share": ("percent", 24),
    }
    assert {p.source_url for s in series.values() for p in s.points} == {URL}


def test_a_forecast_has_21_rising_quantiles_for_each_next_quarter():
    result = forecast_market("down_round_share", 5, fake_model, FIXTURE)
    assert [q.quarter for q in result.quarters] == [
        "2026-Q1",
        "2026-Q2",
        "2026-Q3",
        "2026-Q4",
        "2027-Q1",
    ]
    for quarter in result.quarters:
        assert len(quarter.quantiles) == len(result.levels) == 21
        assert list(quarter.quantiles) == sorted(quarter.quantiles)
    assert result.history[-1].quarter == "2025-Q4"
    assert (result.model, result.model_revision) == (market.MODEL, MODEL_REVISION)
    assert result.unit == "percent"


def test_the_model_and_the_baseline_get_the_history_from_old_to_new(tmp_path):
    seen = []

    def model(values, horizon):
        seen.append((list(values), horizon))
        return fake_model(values, horizon)

    values = {"2024-Q1": "9", "2025-Q1": "4", "2024-Q3": "2", "2024-Q2": "1", "2024-Q4": "3"}
    path = write(tmp_path, *(row(quarter, value) for quarter, value in values.items()))
    result = forecast_market("down_round_share", 6, model, path)
    assert seen == [([9, 1, 2, 3, 4], 6)]
    assert [q.seasonal_naive for q in result.quarters] == [1, 2, 3, 4, 1, 2]


def test_two_runs_give_identical_output():
    first, second = (
        forecast_market("down_round_share", 4, fake_model, FIXTURE).model_dump_json()
        for _ in range(2)
    )
    assert first == second


def test_an_unknown_series_gives_no_forecast():
    assert forecast_market("no_such_series", 4, fake_model, FIXTURE) is None


@pytest.mark.parametrize(("horizon", "last"), [(1, "2026-Q1"), (40, "2035-Q4")])
def test_the_shortest_and_the_longest_horizon_are_accepted(horizon, last):
    quarters = forecast_market("down_round_share", horizon, fake_model, FIXTURE).quarters
    assert (len(quarters), quarters[-1].quarter) == (horizon, last)


@pytest.mark.parametrize("horizon", [0, -1, 41])
def test_a_horizon_out_of_range_is_an_error(horizon):
    with pytest.raises(ValueError, match="horizon must be from 1 to 40"):
        forecast_market("down_round_share", horizon, fake_model, FIXTURE)


def test_seasonal_naive_repeats_the_last_four_quarters():
    assert seasonal_naive([1, 2, 3, 10, 20, 30, 40], 6) == [10, 20, 30, 40, 10, 20]
    assert seasonal_naive([1, 2, 3, 4], 1) == [1]
    with pytest.raises(ValueError, match="at least 4 quarters"):
        seasonal_naive([1, 2, 3], 1)


@pytest.mark.parametrize("count", [20, 22])
def test_a_quarter_needs_exactly_21_quantiles(count):
    with pytest.raises(ValidationError, match="expected 21 quantiles"):
        QuarterForecast(quarter="2026-Q1", quantiles=tuple(range(count)), seasonal_naive=1)


def test_quantiles_that_decrease_are_refused():
    def crossing(values, horizon):
        return [[1.0] * 20 + [0.9]] * horizon

    with pytest.raises(ValidationError, match="must not decrease"):
        forecast_market("down_round_share", 1, crossing, FIXTURE)


def test_a_model_that_returns_too_few_quarters_is_refused():
    with pytest.raises(ValueError, match="returned 1 quarters instead of 2"):
        forecast_market("down_round_share", 2, lambda v, h: fake_model(v, 1), FIXTURE)


@pytest.mark.parametrize(
    ("bad", "column"),
    [
        (row("2025Q3"), "quarter"),
        (row("2025-Q5"), "quarter"),
        (row(value='"1,000"'), "value"),
        (row(value="17.5%"), "value"),
        (row(value="$17"), "value"),
        (row(value=""), "value"),
        (row(value="nan"), "value"),
        (row(unit="eur"), "unit"),
        (row(url=""), "source_url"),
        (row(url="http://example.com/a"), "source_url"),
        (row(series="Down Rounds"), "series_id"),
        (row(value="1,000"), "row"),
        ("# a comment", "row"),
    ],
)
def test_a_bad_cell_is_rejected_with_its_row_and_column(tmp_path, bad, column):
    path = write(tmp_path, row("2024-Q4", series="other"), bad)
    assert rejected(path) == [(3, column)]


def year(**cells):
    return [row(f"2024-Q{number}", **cells) for number in range(1, 5)]


@pytest.mark.parametrize("value", ["100.01", "1775"])
def test_a_percent_above_100_is_rejected(tmp_path, value):
    path = write(tmp_path, *year(), row(value=value))
    assert rejected(path) == [(6, "value")]


def test_a_percent_above_100_is_listed_beside_the_other_errors_of_its_row(tmp_path):
    path = write(tmp_path, *year(), row("2025Q1", value="1775"))
    assert rejected(path) == [(6, "quarter"), (6, "value")]


@pytest.mark.parametrize(("value", "unit"), [("100", "percent"), ("1775", "usd_millions")])
def test_a_percent_of_100_and_a_larger_dollar_value_are_accepted(tmp_path, value, unit):
    path = write(tmp_path, *year(unit=unit), row(value=value, unit=unit))
    assert load_market_series(path)["down_round_share"].points[-1].value == float(value)


@pytest.mark.parametrize("unit", ["percent", "usd_millions"])
def test_a_number_too_large_to_store_is_rejected_with_its_row_and_column(tmp_path, unit):
    path = write(tmp_path, *year(unit="usd_millions"), row(value="9" * 400, unit=unit))
    assert rejected(path) == [(6, "value")]


def test_every_error_is_listed(tmp_path):
    path = write(tmp_path, row("2025Q1"), row(), row(value="x", unit="y"))
    assert rejected(path) == [(2, "quarter"), (4, "value"), (4, "unit")]


@pytest.mark.parametrize(
    ("second", "column", "message"),
    [
        (row("2025-Q3"), "quarter", "2025-Q2 is missing before 2025-Q3"),
        (row("2025-Q1"), "quarter", "2025-Q1 appears twice"),
        (row("2025-Q2", unit="usd_millions"), "unit", "already uses 'percent'"),
    ],
)
def test_a_series_with_a_gap_a_repeat_or_two_units_is_rejected(tmp_path, second, column, message):
    year_before = [row(f"2024-Q{number}") for number in (2, 3, 4)]
    path = write(tmp_path, row("2025-Q1"), second, *year_before)
    assert rejected(path) == [(3, column)]
    with pytest.raises(MarketDataError, match=message):
        load_market_series(path)


def test_a_mistyped_series_id_on_the_newest_row_is_rejected(tmp_path):
    path = tmp_path / "sources.csv"
    kept, newest = FIXTURE.read_text().rsplit("down_round_share", 1)
    path.write_text(kept + "down_round_shares" + newest)
    assert rejected(path) == [(49, "series_id")]
    with pytest.raises(MarketDataError, match="'down_round_shares' has 1 of the 4 quarters"):
        load_market_series(path)


def test_a_series_needs_four_quarters(tmp_path):
    three = year(series="other")[:3]
    path = write(tmp_path, *three, *year())
    assert rejected(path) == [(2, "series_id"), (3, "series_id"), (4, "series_id")]
    assert len(load_market_series(write(tmp_path, *year()))["down_round_share"].points) == 4


def test_the_unit_most_rows_use_is_the_right_one(tmp_path):
    path = write(tmp_path, row("2023-Q4", unit="usd_millions"), *year())
    assert rejected(path) == [(2, "unit")]
    with pytest.raises(MarketDataError, match="'usd_millions': this series already uses 'percent'"):
        load_market_series(path)


def test_two_units_used_equally_often_are_both_reported(tmp_path):
    dollars, percents = year(unit="usd_millions")[:2], year()[2:]
    path = write(tmp_path, *dollars, *percents)
    assert rejected(path) == [(2, "unit"), (3, "unit"), (4, "unit"), (5, "unit")]
    with pytest.raises(MarketDataError) as caught:
        load_market_series(path)
    assert "already uses" not in str(caught.value)


def test_quarters_may_be_in_any_order_and_cross_a_year(tmp_path):
    path = write(
        tmp_path,
        row("2025-Q1", "2"),
        row("2024-Q4", "1"),
        row("2025-Q2", "3"),
        row("2024-Q3", "0"),
    )
    points = load_market_series(path)["down_round_share"].points
    assert [(p.quarter, p.value) for p in points] == [
        ("2024-Q3", 0),
        ("2024-Q4", 1),
        ("2025-Q1", 2),
        ("2025-Q2", 3),
    ]


@pytest.mark.parametrize(
    "header", ["quarter,series_id,value,unit,source_url", HEADER + ",note", "", "\ufeff" + HEADER]
)
def test_a_wrong_header_is_rejected(tmp_path, header):
    assert rejected(write(tmp_path, row(), header=header)) == [(1, "header")]


@pytest.mark.parametrize("line", [2, 4])
def test_an_unclosed_quote_is_reported_where_it_opens(tmp_path, line):
    rows = [*year(), row()]
    rows[line - 2] = rows[line - 2].replace("https", '"https')
    assert rejected(write(tmp_path, *rows)) == [(line, "file")]


def test_a_quote_closed_on_a_later_row_is_reported_where_it_opens(tmp_path):
    rows = year()
    rows[1] = rows[1].replace("https", '"https')
    rows[2] += '"'
    assert rejected(write(tmp_path, *rows)) == [(3, "source_url")]


def test_a_byte_order_mark_is_named_in_the_error(tmp_path):
    path = write(tmp_path, *year(), header="\ufeff" + HEADER)
    assert rejected(path) == [(1, "header")]
    with pytest.raises(MarketDataError, match="byte order mark.*without a BOM"):
        load_market_series(path)


def test_a_file_without_data_or_not_in_utf8_is_rejected(tmp_path):
    assert rejected(write(tmp_path)) == [(1, "file")]
    (tmp_path / "sources.csv").write_bytes(b"\xff\xfe")
    assert rejected(tmp_path / "sources.csv") == [(1, "file")]


def test_a_missing_file_points_to_the_guide(tmp_path):
    path = tmp_path / "sources.csv"
    with pytest.raises(FileNotFoundError) as caught:
        forecast_market("down_round_share", 4, fake_model, path)
    assert str(path) in str(caught.value)
    assert "data/market/README.md" in str(caught.value)


class FakeTimestral:
    levels = QUANTILE_LEVELS
    loaded = None

    @classmethod
    def from_pretrained(cls, name, **options):
        cls.loaded = (name, options)
        return SimpleNamespace(quantile_levels=cls.levels)


def test_the_model_is_pinned_and_stays_on_the_cpu(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "timestral", SimpleNamespace(TimestralForecaster=FakeTimestral)
    )
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    timestral_forecaster()
    assert FakeTimestral.loaded == (
        "mistralai/Timestral-209M",
        {"device": "cpu", "revision": MODEL_REVISION},
    )
    monkeypatch.setattr(FakeTimestral, "levels", (0.1, 0.5, 0.9))
    with pytest.raises(RuntimeError, match="other quantile levels"):
        timestral_forecaster()


@pytest.mark.parametrize("kind", ["folder", "file"])
def test_a_local_copy_never_replaces_the_pinned_model(tmp_path, monkeypatch, kind):
    monkeypatch.setitem(
        sys.modules, "timestral", SimpleNamespace(TimestralForecaster=FakeTimestral)
    )
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    monkeypatch.setattr(FakeTimestral, "loaded", None)
    monkeypatch.chdir(tmp_path)
    local = tmp_path / "mistralai/Timestral-209M"
    if kind == "folder":
        local.mkdir(parents=True)
    else:
        local.parent.mkdir()
        local.write_text("")
    with pytest.raises(RuntimeError, match="move or rename"):
        timestral_forecaster()
    assert FakeTimestral.loaded is None
    local.rename(tmp_path / "elsewhere")
    timestral_forecaster()
    assert FakeTimestral.loaded is not None


def test_the_adapter_returns_the_first_series_of_the_first_batch(monkeypatch):
    asked = []
    right, wrong = [[1.0, 2.0], [3.0, 4.0]], [[9.0, 9.0], [9.0, 9.0]]
    quantiles = {
        (0, 0): SimpleNamespace(tolist=lambda: right),
        (0, 1): SimpleNamespace(tolist=lambda: wrong),
        (1, 0): SimpleNamespace(tolist=lambda: wrong),
    }

    def forecast(context, horizon):
        asked.append((context, horizon))
        return SimpleNamespace(quantiles=quantiles)

    class Model:
        @staticmethod
        def from_pretrained(name, **options):
            return SimpleNamespace(quantile_levels=QUANTILE_LEVELS, forecast=forecast)

    numpy = SimpleNamespace(asarray=lambda values, dtype: (list(values), dtype))
    monkeypatch.setitem(sys.modules, "timestral", SimpleNamespace(TimestralForecaster=Model))
    monkeypatch.setitem(sys.modules, "numpy", numpy)
    assert timestral_forecaster()([5.0, 6.0, 7.0], 2) == right
    assert asked == [(([5.0, 6.0, 7.0], "float32"), 2)]


def forecasting_deps(tmp_path):
    deps = make_deps(tmp_path)
    deps.load_forecaster = lambda: fake_model
    deps.market_data = FIXTURE
    return deps


def test_the_tool_returns_a_forecast_and_writes_no_trace_without_a_run(tmp_path):
    deps = forecasting_deps(tmp_path)
    result = call(deps, "forecast_market", series_id="down_round_share", horizon=2)
    content = result.structured_content
    assert (content["status"], len(content["forecast"]["quarters"])) == ("ok", 2)
    assert not deps.runs.exists()


def test_the_tool_reports_an_unknown_series_as_missing_evidence(tmp_path):
    deps = forecasting_deps(tmp_path)
    content = call(deps, "forecast_market", series_id="nope", horizon=2).structured_content
    assert (content["status"], content["forecast"]) == ("missing_evidence", None)
    assert "nope" in content["reason"]


def test_the_tool_refuses_bad_input_and_a_missing_file_or_model(tmp_path):
    deps = forecasting_deps(tmp_path)
    ask = {"series_id": "down_round_share", "horizon": 2}
    assert "horizon must be" in refusal(deps, "forecast_market", **ask | {"horizon": 0})
    assert "together" in refusal(deps, "forecast_market", **ask, run_id="r1")
    assert refusal(deps, "forecast_market", **ask, document_id="", run_id="")

    def not_installed():
        raise ModuleNotFoundError("No module named 'timestral'")

    deps.load_forecaster = not_installed
    assert "model is not available" in refusal(deps, "forecast_market", **ask)
    deps.market_data = tmp_path / "none.csv"
    assert "data/market/README.md" in refusal(deps, "forecast_market", **ask)


def test_the_tool_adds_the_forecast_to_an_existing_run(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)
    filing.run()
    filing.deps.load_forecaster = lambda: fake_model
    filing.deps.market_data = FIXTURE
    ask = {"series_id": "down_round_share", "horizon": 1, "document_id": "d", "run_id": "r1"}
    result = call(filing.deps, "forecast_market", **ask)
    record = traces.read("r1", filing.runs)[-1]
    assert (record.step, record.input) == ("forecast_market", ask)
    assert record.output == result.structured_content


def test_the_real_file_is_the_default():
    assert Path("data/market/sources.csv") == SOURCES


@pytest.mark.parametrize(
    "ask",
    [
        {"series_id": "nope", "horizon": 2},
        {"series_id": "down_round_share", "horizon": 0},
        {"series_id": "down_round_share", "horizon": 2},
    ],
)
def test_the_tool_without_a_model_set_up_says_so_first(tmp_path, ask):
    deps = forecasting_deps(tmp_path)
    deps.load_forecaster = None
    deps.market_data = tmp_path / "none.csv"
    assert refusal(deps, "forecast_market", **ask).endswith("no forecasting model is set up")
