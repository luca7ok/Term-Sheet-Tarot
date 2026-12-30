from tarot.forecasting.market import MODEL, MODEL_REVISION, Forecaster, predict
from tarot.ingest.company import get_cap_table, get_kpi_series
from tarot.ingest.parse import Store
from tarot.schemas.company import month_index, month_text
from tarot.schemas.forecast import MEDIAN, MonthForecast, Runway, RunwayForecast

MAX_HORIZON = 36
MARKET_ONLY = "Market-only forecast (insufficient KPI history)."


class UnknownCompany(LookupError):
    pass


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
    if isinstance(horizon, bool) or not 1 <= horizon <= MAX_HORIZON:
        raise ValueError(f"horizon must be from 1 to {MAX_HORIZON} months")
    series = get_kpi_series(store, company_id)
    if series is None and get_cap_table(store, company_id) is None:
        raise UnknownCompany(f"there is no data for company {company_id!r}")
    if series is None or series.too_short_to_forecast:
        return None
    cash = predict(forecaster, [float(month.cash) for month in series.months], horizon, "months")
    revenue = predict(
        forecaster, [float(month.revenue) for month in series.months], horizon, "months"
    )
    last = month_index(series.months[-1].month)
    months = tuple(
        MonthForecast(month=month_text(last + step), cash=tuple(money), revenue=tuple(sales))
        for step, (money, sales) in enumerate(zip(cash, revenue, strict=True), 1)
    )
    return RunwayForecast(
        company_id=company_id,
        history=series.months,
        months=months,
        runway_months=_runway(series.months[-1].cash <= 0, months),
        model=MODEL,
        model_revision=MODEL_REVISION,
    )
