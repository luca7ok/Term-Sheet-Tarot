from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from tarot.schemas.base import TarotModel
from tarot.schemas.extraction import ExtractedClause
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
    rank: int = Field(ge=1, le=10, strict=True)  # 1 is the Ace
    orientation: Orientation


class FactSheet(TarotModel):
    """The only things a composer may see. The evidence quotes are the only document text."""

    clause: ExtractedClause
    rule_result: RuleResult
    card: Card
    payout: PayoutResult | None  # None: no deal numbers; no default, so never omitted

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
    figure: Literal[
        "exit_value", "payouts", "benchmark_payouts", "difference"
    ]  # PayoutResult fields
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
    claims: tuple[Claim, ...] = Field(min_length=1)  # an empty one would pass every check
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
