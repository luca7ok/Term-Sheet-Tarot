from decimal import Decimal

import pytest
from pydantic import ValidationError
from test_company import CAP_HEADER, COMMON, PREFERRED, lines, parse
from test_mcp_server import call, make_deps, refusal, session
from test_slice import ONE_X, ONE_X_REPLY, FilingWithFakeModel

from tarot.forecasting.market import MODEL, MODEL_REVISION
from tarot.forecasting.runway import UnknownCompany, forecast_runway
from tarot.ingest.company import CompanyDataKind, put_company_data
from tarot.schemas.company import KpiMonth, KpiSeries
from tarot.schemas.forecast import MEDIAN, QUANTILE_LEVELS


class TrendModel:
    def __init__(self, spread=30):
        self.calls = []
        self.spread = spread

    def __call__(self, values, horizon):
        self.calls.append((list(values), horizon))
        last, step = values[-1], values[-1] - values[-2]
        return [
            [last + step * month + (level - 0.5) * self.spread for level in QUANTILE_LEVELS]
            for month in range(1, horizon + 1)
        ]


def kpis(cash, revenue=None, company_id="acme"):
    revenue = revenue or [5] * len(cash)
    rows = tuple(
        KpiMonth(
            month=f"{2024 + i // 12}-{i % 12 + 1:02d}",
            revenue=Decimal(revenue[i]),
            burn=Decimal(10),
            cash=Decimal(cash[i]),
        )
        for i in range(len(cash))
    )
    return KpiSeries(company_id=company_id, months=rows)


def store_with(tmp_path, series):
    store = make_deps(tmp_path).store
    put_company_data(store, series, file_name="k.csv", content=b"k")
    return store


def falling(count=12, last=30, step=10):
    return [last + step * (count - 1 - i) for i in range(count)]


def test_runway_is_the_first_month_whose_median_cash_is_exactly_zero(tmp_path):
    model = TrendModel()
    store = store_with(tmp_path, kpis(falling()))
    result = forecast_runway("acme", 3, model, store)
    assert result.runway_months == 3
    assert [month.month for month in result.months] == ["2025-01", "2025-02", "2025-03"]
    assert len(model.calls) == 2


def test_a_median_just_above_zero_is_not_the_end_of_the_cash(tmp_path):
    store = store_with(tmp_path, kpis(falling(last=Decimal("30.000001"))))
    assert forecast_runway("acme", 3, TrendModel(), store).runway_months == "beyond_horizon"


def test_runway_is_the_first_month_whose_median_is_below_zero(tmp_path):
    store = store_with(tmp_path, kpis(falling(last=25)))
    assert forecast_runway("acme", 6, TrendModel(), store).runway_months == 3


def test_cash_that_lasts_past_the_horizon_is_beyond_the_horizon(tmp_path):
    store = store_with(tmp_path, kpis(falling()))
    result = forecast_runway("acme", 2, TrendModel(), store)
    assert result.runway_months == "beyond_horizon"
    assert [month.cash[MEDIAN] for month in result.months] == [20, 10]


def test_only_the_median_counts_not_a_low_quantile(tmp_path):
    store = store_with(tmp_path, kpis(falling()))
    result = forecast_runway("acme", 2, TrendModel(spread=100), store)
    assert result.months[0].cash[0] < 0
    assert result.runway_months == "beyond_horizon"


@pytest.mark.parametrize("last", ["0", "-5"])
def test_cash_already_gone_in_the_last_known_month_is_zero_runway(tmp_path, last):
    rising = [Decimal(last) - 10 * (11 - i) for i in range(12)]
    store = store_with(tmp_path, kpis(rising))
    result = forecast_runway("acme", 3, TrendModel(), store)
    assert result.months[0].cash[MEDIAN] > 0
    assert result.runway_months == 0


def test_cash_just_above_zero_in_the_last_known_month_is_not_zero_runway(tmp_path):
    rising = [Decimal("0.000001") - 10 * (11 - i) for i in range(12)]
    store = store_with(tmp_path, kpis(rising))
    assert forecast_runway("acme", 3, TrendModel(), store).runway_months == "beyond_horizon"


def test_the_model_reads_cash_and_revenue_from_old_to_new(tmp_path):
    model = TrendModel()
    revenue = list(range(1, 13))
    series = kpis(falling(), revenue)
    store = store_with(tmp_path, series)
    result = forecast_runway("acme", 2, model, store)
    cash = [float(value) for value in falling()]
    assert model.calls == [(cash, 2), ([float(v) for v in revenue], 2)]
    assert [month.revenue[MEDIAN] for month in result.months] == [13, 14]
    assert result.history == series.months
    assert (result.model, result.model_revision) == (MODEL, MODEL_REVISION)


def test_the_forecast_months_cross_a_year(tmp_path):
    store = store_with(tmp_path, kpis(falling(count=17)))
    months = forecast_runway("acme", 9, TrendModel(spread=0), store).months
    assert [month.month for month in months][::4] == ["2025-06", "2025-10", "2026-02"]


@pytest.mark.parametrize("count", [0, 1, 11])
def test_under_12_months_gives_no_forecast_and_never_calls_the_model(tmp_path, count):
    model = TrendModel()
    store = store_with(tmp_path, kpis(falling(count=count)))
    assert forecast_runway("acme", 24, model, store) is None
    assert model.calls == []


def test_12_months_is_enough_to_forecast(tmp_path):
    model = TrendModel()
    store = store_with(tmp_path, kpis(falling(count=12)))
    assert len(forecast_runway("acme", 24, model, store).months) == 24
    assert len(model.calls) == 2


def test_an_unknown_company_is_an_error_not_a_fallback(tmp_path):
    model = TrendModel()
    store = store_with(tmp_path, kpis(falling()))
    with pytest.raises(UnknownCompany, match="'other'"):
        forecast_runway("other", 24, model, store)
    assert model.calls == []


def test_a_company_with_only_a_cap_table_has_no_kpi_history(tmp_path):
    model = TrendModel()
    store = make_deps(tmp_path).store
    table = parse(lines(CAP_HEADER, COMMON, PREFERRED), CompanyDataKind.cap_table)
    put_company_data(store, table, file_name="c.csv", content=b"c")
    assert forecast_runway("acme", 24, model, store) is None
    assert model.calls == []


@pytest.mark.parametrize("horizon", [1, 36])
def test_the_shortest_and_the_longest_horizon_are_accepted(tmp_path, horizon):
    store = store_with(tmp_path, kpis(falling()))
    assert len(forecast_runway("acme", horizon, TrendModel(), store).months) == horizon


@pytest.mark.parametrize("horizon", [0, -1, 37, True, False])
def test_a_horizon_out_of_range_is_an_error(tmp_path, horizon):
    model = TrendModel()
    store = store_with(tmp_path, kpis(falling()))
    with pytest.raises(ValueError, match="horizon must be from 1 to 36 months"):
        forecast_runway("acme", horizon, model, store)
    assert model.calls == []


def test_a_model_that_returns_too_few_months_is_refused(tmp_path):
    store = store_with(tmp_path, kpis(falling()))
    with pytest.raises(ValueError, match="returned 1 months instead of 2"):
        forecast_runway("acme", 2, lambda values, horizon: TrendModel()(values, 1), store)


def test_a_model_that_returns_crossing_quantiles_is_refused(tmp_path):
    store = store_with(tmp_path, kpis(falling()))
    with pytest.raises(ValidationError, match="must not decrease"):
        forecast_runway("acme", 1, lambda values, horizon: [[1.0] * 20 + [0.9]] * horizon, store)


class Loader:
    def __init__(self, model):
        self.model = model
        self.loads = 0

    def __call__(self):
        self.loads += 1
        return self.model


def runway_deps(tmp_path, series=None):
    deps = make_deps(tmp_path)
    loader = Loader(TrendModel())
    deps.load_forecaster = loader
    if series is not None:
        put_company_data(deps.store, series, file_name="k.csv", content=b"k")
    return deps, loader


def test_the_tool_returns_the_forecast_and_writes_no_trace_without_a_run(tmp_path):
    deps, loader = runway_deps(tmp_path, kpis(falling()))
    content = call(deps, "forecast_runway", company_id="acme", horizon=24).structured_content
    assert (content["status"], content["reason"]) == ("ok", None)
    assert content["forecast"]["runway_months"] == 3
    assert len(content["forecast"]["months"]) == 24
    assert len(loader.model.calls) == 2
    assert not deps.runs.exists()


def test_the_tool_reports_beyond_the_horizon_as_text(tmp_path):
    deps, _ = runway_deps(tmp_path, kpis(falling()))
    content = call(deps, "forecast_runway", company_id="acme", horizon=2).structured_content
    assert content["forecast"]["runway_months"] == "beyond_horizon"


@pytest.mark.parametrize("count", [0, 11])
def test_the_tool_falls_back_to_the_market_under_12_months(tmp_path, count):
    deps, loader = runway_deps(tmp_path, kpis(falling(count=count)))
    content = call(deps, "forecast_runway", company_id="acme", horizon=24).structured_content
    assert content == {
        "status": "missing_evidence",
        "reason": "Market-only forecast (insufficient KPI history).",
        "forecast": None,
    }
    assert (loader.loads, loader.model.calls) == (0, [])


def test_the_tool_refuses_an_unknown_company(tmp_path):
    deps, loader = runway_deps(tmp_path, kpis(falling()))
    assert "'other'" in refusal(deps, "forecast_runway", company_id="other", horizon=24)
    assert (loader.loads, loader.model.calls) == (0, [])


def test_the_tool_refuses_bad_input_and_a_missing_model(tmp_path):
    deps, _ = runway_deps(tmp_path, kpis(falling()))
    ask = {"company_id": "acme", "horizon": 24}
    assert "horizon must be" in refusal(deps, "forecast_runway", **ask | {"horizon": 37})
    for flag in (True, False):
        assert refusal(deps, "forecast_runway", **ask | {"horizon": flag})

    def not_installed():
        raise ModuleNotFoundError("No module named 'timestral'")

    deps.load_forecaster = not_installed
    assert "model is not available" in refusal(deps, "forecast_runway", **ask)
    deps.load_forecaster = None
    assert "no forecasting model" in refusal(deps, "forecast_runway", **ask)


@pytest.mark.parametrize("count", [0, 11])
def test_a_short_history_needs_no_model_set_up(tmp_path, count):
    deps, _ = runway_deps(tmp_path, kpis(falling(count=count)))
    deps.load_forecaster = None
    content = call(deps, "forecast_runway", company_id="acme", horizon=24).structured_content
    assert (content["status"], content["reason"]) == (
        "missing_evidence",
        "Market-only forecast (insufficient KPI history).",
    )


def test_the_tool_takes_no_run_handles(tmp_path):
    async def body(client):
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        return set(tools["forecast_runway"].input_schema["properties"])

    assert session(tmp_path, body) == {"company_id", "horizon"}


@pytest.mark.parametrize("count", [12, 11])
def test_a_forecast_leaves_nothing_under_the_runs_folder(tmp_path, count):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)
    filing.run()
    filing.deps.load_forecaster = Loader(TrendModel())
    put_company_data(filing.deps.store, kpis(falling(count=count)), file_name="k", content=b"k")
    before = {path: path.read_bytes() for path in filing.runs.rglob("*") if path.is_file()}
    call(filing.deps, "forecast_runway", company_id="acme", horizon=3)
    after = {path: path.read_bytes() for path in filing.runs.rglob("*") if path.is_file()}
    assert after == before
