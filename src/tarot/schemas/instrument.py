from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from tarot.schemas.base import TarotModel
from tarot.schemas.extraction import Evidence
from tarot.schemas.status import Status


class InstrumentType(StrEnum):
    priced_round = "priced_round"
    safe = "safe"
    unsupported = "unsupported"


class Classification(TarotModel):
    status: Status
    instrument: InstrumentType | None = None
    confidence: float | None = Field(
        default=None, ge=0, le=1, allow_inf_nan=False, description="As the model reported it"
    )
    evidence: Evidence | None = None
    reason: str | None = Field(default=None, description="Why no instrument type is settled")

    @model_validator(mode="after")
    def _status_matches_content(self) -> Self:
        read = (self.instrument, self.confidence, self.evidence)
        if self.status is Status.ok and (None in read or self.reason is not None):
            raise ValueError("an ok classification has a type, a confidence and a quote")
        if self.status is Status.conflict_detected:
            raise ValueError("a classification has no conflict to settle")
        if self.status is not Status.ok and (read != (None, None, None) or self.reason is None):
            raise ValueError("a classification that is not ok has only a reason")
        return self
