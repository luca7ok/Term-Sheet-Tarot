import json

from pydantic import AwareDatetime, Field, JsonValue, field_validator

from tarot.schemas.base import TarotModel
from tarot.schemas.status import RunId, Status


class TraceRecord(TarotModel):
    run_id: RunId
    document_id: str = Field(min_length=1)
    clause_id: str | None = Field(default=None, min_length=1)
    step: str = Field(min_length=1)
    status: Status
    input: dict[str, JsonValue]
    output: dict[str, JsonValue]
    created_at: AwareDatetime

    @field_validator("input", "output")
    @classmethod
    def _finite_numbers(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        json.dumps(value, allow_nan=False)  # raises; pydantic would write NaN as null
        return value
