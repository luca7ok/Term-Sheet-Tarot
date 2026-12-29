from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from tarot.schemas.base import TarotModel


class Comparison(StrEnum):
    agree = "agree"
    differ = "differ"
    not_compared = "not_compared"


class OcrReading(TarotModel):
    attribute: str = Field(min_length=1)
    page: int = Field(ge=1, strict=True)
    first: str = Field(min_length=1, description="The number as the first OCR engine wrote it")
    second: str | None = Field(
        default=None, min_length=1, description="The number as the second OCR engine wrote it"
    )
    comparison: Comparison
    reason: str | None = Field(
        default=None, min_length=1, description="Why the two readings could not be compared"
    )

    candidates: tuple[str, ...] = Field(
        default=(), description="The numbers of the second engine, if more than one fits the place"
    )

    @model_validator(mode="after")
    def _comparison_matches_content(self) -> Self:
        compared = self.comparison is not Comparison.not_compared
        if compared and self.second is None:
            raise ValueError("a comparison needs two readings")
        if compared != (self.reason is None):
            raise ValueError("a reason is required for not_compared and only for it")
        if compared and self.candidates:
            raise ValueError("candidates are only for not_compared")
        return self
