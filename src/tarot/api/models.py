import re
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, StrictBool

from tarot.policy import PolicyResult
from tarot.schemas import RunId, Status, TarotModel
from tarot.schemas.deal import DealTermName, StatedValue
from tarot.schemas.scoring import Money, NonEmpty, PayoutResult
from tarot.slice.run import ClauseReading

_PLAIN_DECIMAL = re.compile(r"\A[0-9]+(?:\.[0-9]{1,6})?\Z")


def _plain_non_negative_money(value: object) -> object:
    if isinstance(value, str) and not _PLAIN_DECIMAL.fullmatch(value):
        raise ValueError("must be plain non-negative decimal digits with up to 6 decimals")
    return value


class UploadAccepted(TarotModel):
    run_id: RunId


class StepDone(TarotModel):
    """One trace record, without its input and output: they hold document text and paths."""

    step: str
    clause_id: str | None
    status: Status


class UploadResult(TarotModel):
    status: Literal["ok", "quarantined"]
    document_id: str
    policy: PolicyResult
    readings: tuple[ClauseReading, ...] = ()


class RunState(TarotModel):
    run_id: RunId
    state: Literal["running", "done", "failed"]
    steps: tuple[StepDone, ...] = ()
    error: str | None = None
    result: UploadResult | None = None


class DealState(TarotModel):
    run_id: RunId
    state: Literal["running", "done", "failed"]
    error: str | None = None


class PayoutRequest(TarotModel):
    clause_id: NonEmpty
    exit_value: Annotated[Money, Field(ge=0), BeforeValidator(_plain_non_negative_money)]


class ConflictingAmount(TarotModel):
    name: DealTermName
    stated: StatedValue


class PayoutContext(TarotModel):
    run_id: RunId
    clause_id: str
    status: Status
    has_deal_terms: StrictBool
    reason: str | None = None
    missing: tuple[DealTermName, ...] = ()
    conflicts: tuple[ConflictingAmount, ...] = ()
    invested: Decimal | None = None
    ownership: Decimal | None = None
    currency: str | None = None
    min_exit: Decimal | None = None
    max_exit: Decimal | None = None
    step: Decimal | None = None
    conversion_point: Decimal | None = None
    benchmark_conversion_point: Decimal | None = None


class PayoutResponse(TarotModel):
    run_id: RunId
    clause_id: str
    status: Status
    reason: str | None = None
    currency: str | None = None
    result: PayoutResult | None = None


class Problem(TarotModel):
    detail: str
