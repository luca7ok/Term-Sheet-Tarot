from typing import Literal

from pydantic import Field

from tarot.policy import PolicyResult
from tarot.schemas import RunId, Status, TarotModel
from tarot.schemas.deal import DealTermName, DealTerms
from tarot.schemas.ocr import Comparison
from tarot.slice.run import ClauseReading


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


class Problem(TarotModel):
    detail: str


class ValidationProblem(Problem):
    field_errors: dict[str, str] = Field(default_factory=dict)
