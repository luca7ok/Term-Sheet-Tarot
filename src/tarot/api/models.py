from decimal import Decimal
from typing import Literal

from pydantic import StrictBool

from tarot.policy import PolicyResult
from tarot.schemas import RunId, Status, TarotModel
from tarot.schemas.deal import DealTermName
from tarot.schemas.scoring import NonEmpty, PayoutResult
from tarot.slice.run import ClauseReading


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


class PayoutRequest(TarotModel):
    clause_id: NonEmpty
    exit_value: NonEmpty


class PayoutContext(TarotModel):
    run_id: RunId
    clause_id: str
    status: Status
    has_deal_terms: StrictBool
    reason: str | None = None
    missing: tuple[DealTermName, ...] = ()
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
