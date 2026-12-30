from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, StrictInt, model_validator

from tarot.ontology.clauses import ClauseType
from tarot.schemas.base import TarotModel
from tarot.schemas.extraction import ExtractedClause
from tarot.schemas.forecast import Quarter, Value
from tarot.schemas.scoring import NonEmpty, PayoutResult, RuleResult
from tarot.schemas.status import Status


class Suit(StrEnum):
    pentacles = "pentacles"
    swords = "swords"
    wands = "wands"


class Orientation(StrEnum):
    upright = "upright"
    reversed = "reversed"


class Card(TarotModel):
    suit: Suit
    rank: int = Field(ge=1, le=10, strict=True)
    orientation: Orientation


class FactSheet(TarotModel):
    """The only things a composer may see."""

    clause: ExtractedClause
    rule_result: RuleResult
    card: Card
    payout: PayoutResult | None

    @model_validator(mode="after")
    def _clause_is_scorable(self) -> Self:
        if self.clause.status is not Status.ok:
            raise ValueError(f"a fact sheet needs an ok clause, not {self.clause.status}")
        for name in ("multiple", "participating"):
            if getattr(self.clause.attributes, name) is None:
                raise ValueError(f"a fact sheet needs a stated {name}")
        return self


class AttributeSource(TarotModel):
    kind: Literal["attribute"] = "attribute"
    name: NonEmpty


class RuleSource(TarotModel):
    kind: Literal["rule"] = "rule"
    rule_id: NonEmpty


class BenchmarkSource(TarotModel):
    kind: Literal["benchmark"] = "benchmark"
    key: NonEmpty


class PayoutSource(TarotModel):
    kind: Literal["payout"] = "payout"
    figure: Literal["exit_value", "payouts", "benchmark_payouts", "difference"]
    holder: NonEmpty | None = None

    @model_validator(mode="after")
    def _holder_fits_figure(self) -> Self:
        if (self.figure == "exit_value") != (self.holder is None):
            raise ValueError("holder is required for every figure except exit_value")
        return self


class Claim(TarotModel):
    """One sentence and its one source. The critic (W1-06) checks that the source exists."""

    text: NonEmpty
    source: Annotated[
        AttributeSource | RuleSource | BenchmarkSource | PayoutSource,
        Field(discriminator="kind"),
    ]


class Paragraph(TarotModel):
    claims: tuple[Claim, ...] = Field(min_length=1)
    is_fallback: StrictBool


class Check(StrEnum):
    """The §3.5 checks, declared in the order they run."""

    citation = "citation"
    evidence = "evidence"
    number = "number"
    polarity = "polarity"
    card = "card"
    policy = "policy"


class CheckFailure(TarotModel):
    check: Check
    message: NonEmpty


class VerifierReport(TarotModel):
    passed: StrictBool
    failures: tuple[CheckFailure, ...]

    @model_validator(mode="after")
    def _passed_matches_failures(self) -> Self:
        if self.passed == bool(self.failures):
            raise ValueError("a report passes if and only if it has no failures")
        return self


Score = Annotated[int, Field(ge=0, le=100, strict=True)]
RunwayMonths = Annotated[StrictInt, Field(ge=0)] | Literal["beyond_horizon"]


class ScoredClause(TarotModel):
    clause_id: NonEmpty
    clause_type: ClauseType
    status: Status
    result: RuleResult | None

    @model_validator(mode="after")
    def _only_an_ok_clause_has_a_score(self) -> Self:
        if (self.status is Status.ok) != (self.result is not None):
            raise ValueError("a clause has a rule result if and only if its status is ok")
        return self


class InsufficientData(TarotModel):
    kind: Literal["insufficient_data"] = "insufficient_data"
    label: Literal["Insufficient data"] = "Insufficient data"
    reason: NonEmpty
    held: tuple[NonEmpty, ...] = Field(
        default=(), description="Clauses of this domain not drawn because their status is not ok"
    )


class ClauseCard(TarotModel):
    kind: Literal["card"] = "card"
    card: Card
    score: Score
    clause_id: NonEmpty
    clause_type: ClauseType
    worse_than_benchmark: StrictBool
    held: tuple[NonEmpty, ...] = Field(
        default=(), description="Clauses of this domain not drawn because their status is not ok"
    )


class FutureCard(TarotModel):
    kind: Literal["card"] = "card"
    card: Card
    score: Score
    series_id: NonEmpty
    forecast: Value = Field(description="The mean of the medians of the next quarters")
    forecast_quarters: tuple[Quarter, ...] = Field(min_length=1)
    quarters_below: int = Field(ge=0, strict=True)
    quarters_counted: int = Field(ge=1, strict=True)
    market_score: Value
    runway_months: RunwayMonths | None = Field(description="Given by the caller")
    runway_score: Value | None
    market_only: NonEmpty | None = Field(description="Why the runway is not in the score")

    @model_validator(mode="after")
    def _runway_is_scored_or_explained(self) -> Self:
        if self.quarters_below > self.quarters_counted:
            raise ValueError("more quarters below the forecast than quarters counted")
        if (self.runway_score is None) == (self.market_only is None):
            raise ValueError("a Future card has a runway score or says why it is market-only")
        if self.runway_score is not None and self.runway_months is None:
            raise ValueError("a runway score needs the runway months")
        return self


class Spread(TarotModel):
    economics: Annotated[ClauseCard | InsufficientData, Field(discriminator="kind")]
    control: Annotated[ClauseCard | InsufficientData, Field(discriminator="kind")]
    future: Annotated[FutureCard | InsufficientData, Field(discriminator="kind")]
    patterns: tuple[NonEmpty, ...] = Field(description="Matched risk patterns. Not in any score")
    not_checked: tuple[NonEmpty, ...] = Field(
        description=(
            "Clauses that no risk pattern was tested on; finding no pattern for them does not"
            " mean they are safe"
        )
    )
    future_rules_version: NonEmpty
