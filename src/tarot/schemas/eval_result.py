from typing import Self

from pydantic import Field, FiniteFloat, model_validator

from tarot.schemas.base import TarotModel


class MetricResult(TarotModel):
    name: str = Field(min_length=1)
    baseline: FiniteFloat
    proposed: FiniteFloat
    delta: FiniteFloat
    ci_95: tuple[FiniteFloat, FiniteFloat]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.delta != self.proposed - self.baseline:
            raise ValueError("delta must equal proposed - baseline")
        if self.ci_95[0] > self.ci_95[1]:
            raise ValueError("ci_95 lower bound is above the upper bound")
        return self


class EvalResult(TarotModel):
    exp_id: str = Field(min_length=1)
    dataset_version: str = Field(min_length=1)
    corpus_snapshot: str = Field(min_length=1)
    case_ids_hash: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    n_cases: int = Field(ge=1)
    metrics: tuple[MetricResult, ...] = Field(min_length=1)
