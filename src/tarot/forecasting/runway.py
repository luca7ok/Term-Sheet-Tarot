from tarot.forecasting.market import MODEL, MODEL_REVISION, Forecaster
from tarot.ingest.company import get_cap_table, get_kpi_series
from tarot.ingest.parse import Store
from tarot.schemas.company import month_index
from tarot.schemas.forecast import MEDIAN, MonthForecast, Runway, RunwayForecast

MAX_HORIZON = 36
MARKET_ONLY = "Market-only forecast (insufficient KPI history)."


class UnknownCompany(LookupError):
    pass


def _month(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _predict(forecaster: Forecaster, values: list[float], horizon: int) -> list[list[float]]:
    predicted = forecaster(values, horizon)
    if len(predicted) != horizon:
        raise ValueError(f"the model returned {len(predicted)} months instead of {horizon}")
    return predicted


def _runway(last_cash_is_gone: bool, months: tuple[MonthForecast, ...]) -> Runway:
    if last_cash_is_gone:
        return 0
    return next(
        (step for step, month in enumerate(months, 1) if month.cash[MEDIAN] <= 0),
        "beyond_horizon",
    )


def forecast_runway(
    company_id: str, horizon: int, forecaster: Forecaster, store: Store
) -> RunwayForecast | None:
    if not 1 <= horizon <= MAX_HORIZON:
        raise ValueError(f"horizon must be from 1 to {MAX_HORIZON} months")
    series = get_kpi_series(store, company_id)
    if series is None and get_cap_table(store, company_id) is None:
        raise UnknownCompany(f"there is no data for company {company_id!r}")
    if series is None or series.too_short_to_forecast:
        return None
    cash = _predict(forecaster, [float(month.cash) for month in series.months], horizon)
    revenue = _predict(forecaster, [float(month.revenue) for month in series.months], horizon)
    last = month_index(series.months[-1].month)
    months = tuple(
        MonthForecast(month=_month(last + step), cash=cash_quantiles, revenue=revenue_quantiles)
        for step, (cash_quantiles, revenue_quantiles) in enumerate(
            zip(cash, revenue, strict=True), 1
        )
    )
    return RunwayForecast(
        company_id=company_id,
        history=series.months,
        months=months,
        runway_months=_runway(series.months[-1].cash <= 0, months),
        model=MODEL,
        model_revision=MODEL_REVISION,
    )
