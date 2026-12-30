from itertools import pairwise
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, StrictInt

from tarot.schemas.base import TarotModel
from tarot.schemas.company import MIN_KPI_MONTHS, KpiMonth, Month
from tarot.schemas.scoring import NonEmpty

QUANTILE_LEVELS = (0.01, *(step / 20 for step in range(1, 20)), 0.99)
MEDIAN = QUANTILE_LEVELS.index(0.5)

Quarter = Annotated[str, Field(pattern=r"^\d{4}-Q[1-4]$")]
Unit = Literal["usd_millions", "percent"]
Value = Annotated[float, Field(allow_inf_nan=False)]


def _never_decreasing(quantiles: tuple[float, ...]) -> tuple[float, ...]:
    if len(quantiles) != len(QUANTILE_LEVELS):
        raise ValueError(f"expected {len(QUANTILE_LEVELS)} quantiles")
    if any(low > high for low, high in pairwise(quantiles)):
        raise ValueError("quantiles must not decrease from low to high")
    return quantiles


Quantiles = Annotated[
    tuple[Value, ...],
    AfterValidator(_never_decreasing),
    Field(description="One value per level, from low to high"),
]
Runway = Annotated[StrictInt, Field(ge=0)] | Literal["beyond_horizon"]


class MarketPoint(TarotModel):
    quarter: Quarter
    value: Value
    source_url: str = Field(pattern=r"^https://[^\s/]+")


class QuarterForecast(TarotModel):
    quarter: Quarter
    quantiles: Quantiles
    seasonal_naive: Value = Field(
        description="Baseline: the latest known value for the same quarter of the year"
    )


class QuantileForecast(TarotModel):
    series_id: str
    unit: Unit
    levels: tuple[float, ...] = QUANTILE_LEVELS
    history: tuple[MarketPoint, ...] = Field(min_length=1)
    quarters: tuple[QuarterForecast, ...] = Field(min_length=1)
    model: str
    model_revision: str


class MonthForecast(TarotModel):
    month: Month
    cash: Quantiles
    revenue: Quantiles


class RunwayForecast(TarotModel):
    company_id: NonEmpty
    levels: tuple[float, ...] = QUANTILE_LEVELS
    history: tuple[KpiMonth, ...] = Field(min_length=MIN_KPI_MONTHS)
    months: tuple[MonthForecast, ...] = Field(min_length=1)
    runway_months: Runway = Field(
        description=(
            "Months until the median cash is 0 or below. 0 when the last known cash is 0 or below."
        )
    )
    model: str
    model_revision: str
