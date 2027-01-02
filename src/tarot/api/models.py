from typing import Literal

from tarot.policy import PolicyResult
from tarot.schemas import RunId, Status, TarotModel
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


class Problem(TarotModel):
    detail: str
