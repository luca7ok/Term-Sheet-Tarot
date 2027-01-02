import re
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, StrictBool

from tarot.policy import PolicyResult
from tarot.schemas import RunId, Status, TarotModel
from tarot.schemas.deal import DealTermName, DealTerms, StatedValue
from tarot.schemas.ocr import Comparison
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


class OcrDoubt(TarotModel):
    scope: Literal["clause", "deal"]
    clause_id: str | None = None
    attribute: str
    page: int
    first: str
    second: str | None = None
    comparison: Comparison
    reason: str | None = None
    candidates: tuple[str, ...] = ()
    image_url: str | None = None


class UploadResult(TarotModel):
    status: Literal["ok", "quarantined"]
    document_id: str
    policy: PolicyResult
    readings: tuple[ClauseReading, ...] = ()
    ocr_doubts: tuple[OcrDoubt, ...] = ()


class DealReview(TarotModel):
    deal: DealTerms
    ocr_doubts: tuple[OcrDoubt, ...] = ()


class ClauseChoiceInput(TarotModel):
    clause_id: str = Field(min_length=1)
    attribute: str = Field(min_length=1)
    value: bool | int | float | str | list[str] | None


class DealChoiceInput(TarotModel):
    name: DealTermName
    value: str
    currency: str | None = None


class ConfirmRequest(TarotModel):
    clauses: tuple[ClauseChoiceInput, ...] = ()
    deal_terms: tuple[DealChoiceInput, ...] = ()


class ConfirmResponse(TarotModel):
    result: UploadResult
    deal: DealTerms | None = None
    deal_doubts: tuple[OcrDoubt, ...] = ()
    warnings: tuple[str, ...] = ()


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


class ValidationProblem(Problem):
    field_errors: dict[str, str] = Field(default_factory=dict)
