from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from tarot.schemas.base import TarotModel

QUANTILE_LEVELS = (0.01, *(step / 20 for step in range(1, 20)), 0.99)

Quarter = Annotated[str, Field(pattern=r"^\d{4}-Q[1-4]$")]
Unit = Literal["usd_millions", "percent"]
Value = Annotated[float, Field(allow_inf_nan=False)]


class MarketPoint(TarotModel):
    quarter: Quarter
    value: Value
    source_url: str = Field(pattern=r"^https://[^\s/]+")


class QuarterForecast(TarotModel):
    quarter: Quarter
    quantiles: tuple[Value, ...] = Field(description="One value per level, from low to high")
    seasonal_naive: Value = Field(
        description="Baseline: the latest known value for the same quarter of the year"
    )

    @model_validator(mode="after")
    def _quantiles_never_decrease(self) -> Self:
        if len(self.quantiles) != len(QUANTILE_LEVELS):
            raise ValueError(f"expected {len(QUANTILE_LEVELS)} quantiles")
        if any(low > high for low, high in pairwise(self.quantiles)):
            raise ValueError("quantiles must not decrease from low to high")
        return self


class QuantileForecast(TarotModel):
    series_id: str
    unit: Unit
    levels: tuple[float, ...] = QUANTILE_LEVELS
    history: tuple[MarketPoint, ...] = Field(min_length=1)
    quarters: tuple[QuarterForecast, ...] = Field(min_length=1)
    model: str
    model_revision: str
