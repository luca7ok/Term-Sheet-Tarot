from collections.abc import Iterable
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, ValidationInfo, field_validator, model_validator

from tarot.ontology.clauses import (
    AntiDilution,
    AntiDilutionMethod,
    BoardComposition,
    ClauseType,
    DragAlong,
    DragHolder,
    LiquidationPreference,
    ProtectiveProvisions,
    Seniority,
    VetoMatter,
    VotingThreshold,
)
from tarot.schemas.base import TarotModel
from tarot.schemas.span import Span
from tarot.schemas.status import SORTED_IN_JSON, AttributeConflict, Status

PositiveNumber = Annotated[float, Field(gt=0, strict=True, allow_inf_nan=False)]
SeatCount = Annotated[int, Field(ge=0, strict=True)]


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


class AntiDilutionAttributes(TarotModel):
    """None means "not stated", never a guess."""

    method: AntiDilutionMethod | None = None
    pay_to_play: StrictBool | None = None


class BoardCompositionAttributes(TarotModel):
    """None means "not stated", never a guess."""

    investor_seats: SeatCount | None = None
    common_seats: SeatCount | None = None
    independent_seats: SeatCount | None = None

    @model_validator(mode="after")
    def _board_has_a_seat(self) -> Self:
        if self.investor_seats == self.common_seats == self.independent_seats == 0:
            raise ValueError("a board needs at least one seat")
        return self

    @property
    def investor_majority(self) -> bool | None:
        investor, common, independent = (
            self.investor_seats,
            self.common_seats,
            self.independent_seats,
        )
        if investor is None or common is None or independent is None:
            return None
        return investor > common + independent


class DragAlongAttributes(TarotModel):
    trigger_holders: (
        Annotated[frozenset[DragHolder], Field(min_length=1), SORTED_IN_JSON] | None
    ) = None
    founder_carve_outs: StrictBool | None = None


class ProtectiveProvisionsAttributes(TarotModel):
    veto_matters: Annotated[frozenset[VetoMatter], SORTED_IN_JSON] | None = None
    voting_threshold: VotingThreshold | None = None


ClauseAttributes = (
    LiquidationPreferenceAttributes
    | AntiDilutionAttributes
    | BoardCompositionAttributes
    | DragAlongAttributes
    | ProtectiveProvisionsAttributes
)
ExtractedType = Literal[
    ClauseType.liquidation_preference,
    ClauseType.anti_dilution,
    ClauseType.board_composition,
    ClauseType.drag_along,
    ClauseType.protective_provisions,
]
ATTRIBUTES: dict[ClauseType, type[ClauseAttributes]] = {
    ClauseType.liquidation_preference: LiquidationPreferenceAttributes,
    ClauseType.anti_dilution: AntiDilutionAttributes,
    ClauseType.board_composition: BoardCompositionAttributes,
    ClauseType.drag_along: DragAlongAttributes,
    ClauseType.protective_provisions: ProtectiveProvisionsAttributes,
}


def attributes_of(clause_type: ClauseType, value: object) -> object:
    model = ATTRIBUTES[clause_type]
    if isinstance(value, model):
        return value
    if isinstance(value, TarotModel):
        if value.model_dump(exclude_none=True):
            raise ValueError(f"a {clause_type} clause needs {model.__name__}")
        return model()
    return model.model_validate(value)


def _is_empty(names: tuple[str, ...]) -> bool:
    return not names


def _is_not_recorded(names: tuple[str, ...] | None) -> bool:
    return names is None


class ExtractedClause(TarotModel):
    document_id: str = Field(min_length=1)
    clause_id: str = Field(min_length=1)
    clause_type: ExtractedType = ClauseType.liquidation_preference
    series: str | None = None
    status: Status
    spans: tuple[ClauseSpan, ...] = ()
    attributes: ClauseAttributes = Field(
        default=LiquidationPreferenceAttributes(), validate_default=True
    )
    evidence: dict[str, Evidence] = Field(default_factory=dict)
    conflicts: tuple[AttributeConflict, ...] = ()
    confidence: float | None = Field(default=None, ge=0, le=1, strict=True)
    to_review: tuple[str, ...] | None = Field(
        default=None,
        exclude_if=_is_not_recorded,
        description="Attributes in doubt or still needed, apart from those listed in conflicts. "
        "Null if an older run did not record them, so any attribute can be in doubt",
    )
    user_supplied: tuple[str, ...] = Field(
        default=(),
        exclude_if=_is_empty,
        description="Attributes that the user typed, so they have no quote",
    )
    user_confirmed: tuple[str, ...] = Field(
        default=(),
        exclude_if=_is_empty,
        description="Attributes that the user chose from values in the document",
    )
    user_left_out: tuple[str, ...] = Field(
        default=(),
        exclude_if=_is_empty,
        description="Attributes that the document does not state, according to the user",
    )

    @field_validator("attributes", mode="before")
    @classmethod
    def _attributes_of_the_clause_type(cls, value: object, info: ValidationInfo) -> object:
        if "clause_type" not in info.data:
            return value
        return attributes_of(info.data["clause_type"], value)

    def liquidation_terms(self) -> LiquidationPreferenceAttributes:
        if not isinstance(self.attributes, LiquidationPreferenceAttributes):
            raise ValueError(f"{self.clause_id} is {self.clause_type}, not liquidation_preference")
        return self.attributes

    @model_validator(mode="after")
    def _evidence_matches_attributes(self) -> Self:
        stated = self.attributes.model_dump(exclude_none=True).keys()
        typed = set(self.user_supplied) - {"series"}
        if both := typed & self.evidence.keys():
            raise ValueError(f"user-supplied attributes have no quote, unlike {sorted(both)}")
        sourced = typed | self.evidence.keys()
        if stated != sourced:
            raise ValueError(f"attributes and evidence disagree on {sorted(stated ^ sourced)}")
        if not set(self.user_confirmed) <= self.evidence.keys():
            raise ValueError("a confirmed attribute keeps its quote")
        if kept := set(self.user_left_out) & (stated | ({"series"} if self.series else set())):
            raise ValueError(f"attributes that the user left out have a value: {sorted(kept)}")
        return self

    @model_validator(mode="after")
    def _review_names_are_attributes(self) -> Self:
        known = {"series", *ATTRIBUTES[self.clause_type].model_fields}
        if unknown := set(self.to_review or ()) - known:
            raise ValueError(f"unknown attributes to review: {sorted(unknown)}")
        if unknown := set(self.user_left_out) - known:
            raise ValueError(f"unknown attributes left out: {sorted(unknown)}")
        if self.to_review and self.status is Status.ok:
            raise ValueError("ok allows no attributes to review")
        return self

    @model_validator(mode="after")
    def _conflicts_fit_attributes(self) -> Self:
        names = [conflict.attribute for conflict in self.conflicts]
        if len(set(names)) != len(names):
            raise ValueError("an attribute may have only one conflict entry")
        for conflict in self.conflicts:
            for value, _ in conflict.pairs:
                # rejects an unknown name as well as a value of the wrong type or range
                ATTRIBUTES[self.clause_type].model_validate({conflict.attribute: value})
            if getattr(self.attributes, conflict.attribute) is not None:
                raise ValueError(f"conflicting attribute {conflict.attribute!r} must be null")
        return self

    @model_validator(mode="after")
    def _status_matches_content(self) -> Self:
        if (self.status is Status.conflict_detected) != bool(self.conflicts):
            raise ValueError("conflicts are required for conflict_detected and only for it")
        if self.status is Status.missing_evidence and self.evidence:
            raise ValueError("missing_evidence allows no attributes and no evidence")
        if self.status is Status.ok and not self.evidence and not self.user_supplied:
            raise ValueError("ok needs at least one attribute")
        if self.status is Status.ok and self.evidence and not self.spans:
            raise ValueError("ok needs at least one clause span")
        return self


def attributes_to_review(clause: ExtractedClause) -> set[str]:
    conflicting = {conflict.attribute for conflict in clause.conflicts}
    if (conflicting and clause.to_review is None) or (
        clause.status is Status.needs_review and not clause.to_review
    ):
        return ATTRIBUTES[clause.clause_type].model_fields.keys() - conflicting
    return set(clause.to_review or ())


def held_for_review(clause: ExtractedClause, names: Iterable[str]) -> ExtractedClause:
    in_doubt = attributes_to_review(clause)
    added = set(names) - in_doubt - {conflict.attribute for conflict in clause.conflicts}
    if not added or clause.status is Status.missing_evidence:
        return clause
    status = Status.needs_review if clause.status is Status.ok else clause.status
    to_review = tuple(sorted(added | in_doubt))
    return clause.model_copy(update={"status": status, "to_review": to_review})


_GOLD_SENIORITY = {
    StatedSeniority.senior_to_prior_preferred: Seniority.senior,
    StatedSeniority.pari_passu_with_preferred: Seniority.pari_passu,
    StatedSeniority.junior_to_prior_preferred: Seniority.junior,
}


def to_gold(
    clause: ExtractedClause, sole_series: bool
) -> (
    LiquidationPreference
    | AntiDilution
    | BoardComposition
    | DragAlong
    | ProtectiveProvisions
    | None
):
    # a clause that is not ok may have lost its cap, and cap=None means uncapped in the ontology
    if clause.status is not Status.ok:
        return None
    match clause.attributes:
        case AntiDilutionAttributes(
            method=AntiDilutionMethod() as method, pay_to_play=bool() as pay
        ):
            return AntiDilution(method=method, pay_to_play=pay)
        case BoardCompositionAttributes(
            investor_seats=int() as investor,
            common_seats=int() as common,
            independent_seats=int() as independent,
        ):
            return BoardComposition(
                investor_seats=investor, common_seats=common, independent_seats=independent
            )
        case DragAlongAttributes(
            trigger_holders=frozenset() as holders, founder_carve_outs=bool() as carved_out
        ):
            return DragAlong(trigger_holders=holders, founder_carve_outs=carved_out)
        case ProtectiveProvisionsAttributes(
            veto_matters=frozenset() as matters, voting_threshold=VotingThreshold() as threshold
        ):
            return ProtectiveProvisions(veto_matters=matters, voting_threshold=threshold)
        case LiquidationPreferenceAttributes():
            return _liquidation_gold(clause.attributes, sole_series)
    return None


def _liquidation_gold(
    a: LiquidationPreferenceAttributes, sole_series: bool
) -> LiquidationPreference | None:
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
