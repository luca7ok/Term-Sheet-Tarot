from enum import StrEnum
from typing import Annotated, Self

from pydantic import (
    Field,
    PlainSerializer,
    StrictBool,
    StrictInt,
    StrictStr,
    model_validator,
)

from tarot.schemas.base import TarotModel
from tarot.schemas.span import Span

# run_id becomes a folder name under runs/, so the pattern is a security check
RunId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]


class Status(StrEnum):
    ok = "ok"
    missing_evidence = "missing_evidence"
    conflict_detected = "conflict_detected"
    needs_review = "needs_review"


SORTED_IN_JSON = PlainSerializer(sorted, return_type=list[str], when_used="json")

AttributeValue = (
    StrictBool
    | StrictInt
    | Annotated[float, Field(strict=True, allow_inf_nan=False)]
    | StrictStr
    | Annotated[frozenset[StrictStr], SORTED_IN_JSON]
)


class AttributeConflict(TarotModel):
    attribute: str
    pairs: tuple[tuple[AttributeValue, Span], ...] = Field(min_length=2)

    @model_validator(mode="after")
    def _spans_differ(self) -> Self:
        if len({span for _, span in self.pairs}) < 2:
            raise ValueError(f"conflict on {self.attribute!r} needs two different spans")
        return self

    @model_validator(mode="after")
    def _values_differ(self) -> Self:
        if len({value for value, _ in self.pairs}) < 2:
            raise ValueError(f"conflict on {self.attribute!r} needs two different values")
        return self


class RowError(TarotModel):
    row: int = Field(ge=1, strict=True)
    column: str = Field(min_length=1)
    message: str = Field(min_length=1)
