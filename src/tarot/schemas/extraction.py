from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from tarot.ontology.clauses import ClauseType, LiquidationPreference, Seniority
from tarot.schemas.base import TarotModel
from tarot.schemas.span import Span
from tarot.schemas.status import AttributeConflict, Status

PositiveNumber = Annotated[float, Field(gt=0, strict=True, allow_inf_nan=False)]


class StatedSeniority(StrEnum):
    senior_to_common = "senior_to_common"
    senior_to_prior_preferred = "senior_to_prior_preferred"
    pari_passu_with_preferred = "pari_passu_with_preferred"
    junior_to_prior_preferred = "junior_to_prior_preferred"


class DividendsIncluded(StrEnum):
    none = "none"
    declared_unpaid_only = "declared_unpaid_only"
    cumulative = "cumulative"


class ClauseSpan(Span):
    chunk_id: str = Field(min_length=1)
    section: str | None = None


class Evidence(TarotModel):
    quote: str
    span: Span  # document offsets; may lie outside the clause spans (defined terms)

    @model_validator(mode="after")
    def _quote_fills_span(self) -> Self:
        if len(self.quote) != len(self.span):
            raise ValueError(
                f"quote length ({len(self.quote)}) does not match span length ({len(self.span)})"
            )
        return self

    def is_verbatim(self, document_text: str) -> bool:
        """The model holds no source text, so whoever has it must call this."""
        return document_text[self.span.start : self.span.end] == self.quote


class LiquidationPreferenceAttributes(TarotModel):
    """None means "not stated", never a guess."""

    multiple: PositiveNumber | None = None
    participating: StrictBool | None = None
    participation_cap_multiple: PositiveNumber | None = None
    seniority: StatedSeniority | None = None
    dividends_included: DividendsIncluded | None = None
    original_issue_price: PositiveNumber | None = None

    @model_validator(mode="after")
    def _cap_needs_participation(self) -> Self:
        if self.participation_cap_multiple is not None and self.participating is False:
            raise ValueError("participation_cap_multiple is not allowed when not participating")
        return self


class ExtractedClause(TarotModel):
    document_id: str = Field(min_length=1)
    clause_id: str = Field(min_length=1)
    clause_type: Literal[ClauseType.liquidation_preference] = ClauseType.liquidation_preference
    series: str | None = None
    status: Status
    spans: tuple[ClauseSpan, ...] = ()
    attributes: LiquidationPreferenceAttributes = LiquidationPreferenceAttributes()
    evidence: dict[str, Evidence] = Field(default_factory=dict)
    conflicts: tuple[AttributeConflict, ...] = ()
    confidence: float | None = Field(default=None, ge=0, le=1, strict=True)

    @model_validator(mode="after")
    def _evidence_matches_attributes(self) -> Self:
        stated = self.attributes.model_dump(exclude_none=True).keys()
        if stated != self.evidence.keys():
            names = sorted(stated ^ self.evidence.keys())
            raise ValueError(f"attributes and evidence disagree on {names}")
        return self

    @model_validator(mode="after")
    def _conflicts_fit_attributes(self) -> Self:
        names = [conflict.attribute for conflict in self.conflicts]
        if len(set(names)) != len(names):
            raise ValueError("an attribute may have only one conflict entry")
        for conflict in self.conflicts:
            for value, _ in conflict.pairs:
                # rejects an unknown name as well as a value of the wrong type or range
                LiquidationPreferenceAttributes.model_validate({conflict.attribute: value})
            if getattr(self.attributes, conflict.attribute) is not None:
                raise ValueError(f"conflicting attribute {conflict.attribute!r} must be null")
        return self

    @model_validator(mode="after")
    def _status_matches_content(self) -> Self:
        if (self.status is Status.conflict_detected) != bool(self.conflicts):
            raise ValueError("conflicts are required for conflict_detected and only for it")
        if self.status is Status.missing_evidence and self.evidence:
            raise ValueError("missing_evidence allows no attributes and no evidence")
        if self.status is Status.ok and not self.evidence:
            raise ValueError("ok needs at least one attribute")
        if self.status is Status.ok and not self.spans:
            raise ValueError("ok needs at least one clause span")
        return self


_GOLD_SENIORITY = {
    StatedSeniority.senior_to_prior_preferred: Seniority.senior,
    StatedSeniority.pari_passu_with_preferred: Seniority.pari_passu,
    StatedSeniority.junior_to_prior_preferred: Seniority.junior,
}


def to_gold(clause: ExtractedClause, sole_series: bool) -> LiquidationPreference | None:
    # a clause that is not ok may have lost its cap, and cap=None means uncapped in the ontology
    if clause.status is not Status.ok:
        return None
    a = clause.attributes
    if a.multiple is None or a.participating is None or a.seniority is None:
        return None
    seniority = _GOLD_SENIORITY.get(a.seniority)
    if seniority is None and sole_series:  # senior_to_common with no other preferred stock
        seniority = Seniority.pari_passu
    if seniority is None:
        return None
    return LiquidationPreference(
        multiple=a.multiple,
        participating=a.participating,
        cap=a.participation_cap_multiple,
        seniority=seniority,
    )
