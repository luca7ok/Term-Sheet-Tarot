from itertools import pairwise
from typing import Annotated, Self

from pydantic import Field, StrictBool, StrictInt, model_validator

from tarot.schemas.base import TarotModel
from tarot.schemas.scoring import Money, NonEmpty

MIN_KPI_MONTHS = 12

Month = Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
Shares = Annotated[StrictInt, Field(ge=0, le=10**15)]
Rank = Annotated[StrictInt, Field(ge=1, le=1000)]


def month_index(month: str) -> int:
    return int(month[:4]) * 12 + int(month[5:]) - 1


def month_text(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


class CapTableRow(TarotModel):
    holder: NonEmpty
    share_class: NonEmpty
    shares: Shares
    invested: Money = Field(ge=0)
    liquidation_multiple: Money | None = Field(ge=0)
    participating: StrictBool | None
    participation_cap_multiple: Money | None = Field(
        ge=0, description="Null when participation has no cap, or there is no participation"
    )
    seniority_rank: Rank | None = Field(description="1 is paid first. Equal ranks share")

    @property
    def has_preference(self) -> bool:
        return self.liquidation_multiple is not None

    @model_validator(mode="after")
    def _preference_is_whole(self) -> Self:
        stated = {
            value is not None
            for value in (self.liquidation_multiple, self.participating, self.seniority_rank)
        }
        if len(stated) > 1:
            raise ValueError("a preference needs a multiple, participating and a rank")
        cap = self.participation_cap_multiple
        if cap is not None:
            if not self.participating or self.liquidation_multiple is None:
                raise ValueError("only participating shares can have a cap")
            if cap < self.liquidation_multiple:
                raise ValueError("the cap must not be below the liquidation multiple")
        return self


class CapTable(TarotModel):
    company_id: NonEmpty
    rows: tuple[CapTableRow, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _a_class_has_one_set_of_terms(self) -> Self:
        terms: dict[str, tuple[object, ...]] = {}
        for row in self.rows:
            if terms.setdefault(row.share_class, class_terms(row)) != class_terms(row):
                raise ValueError(f"share class {row.share_class!r} has two sets of terms")
        return self


def class_terms(row: CapTableRow) -> tuple[object, ...]:
    return (
        row.liquidation_multiple,
        row.participating,
        row.participation_cap_multiple,
        row.seniority_rank,
    )


class KpiMonth(TarotModel):
    month: Month
    revenue: Money = Field(ge=0)
    burn: Money = Field(ge=-(10**15), description="Cash spent. Negative when cash grew")
    cash: Money = Field(ge=-(10**15))


class KpiSeries(TarotModel):
    company_id: NonEmpty
    months: tuple[KpiMonth, ...]

    @property
    def too_short_to_forecast(self) -> bool:
        return len(self.months) < MIN_KPI_MONTHS

    @model_validator(mode="after")
    def _months_follow_each_other(self) -> Self:
        indexes = [month_index(row.month) for row in self.months]
        if any(later - earlier != 1 for earlier, later in pairwise(indexes)):
            raise ValueError("months must be unique, in order and without gaps")
        return self
