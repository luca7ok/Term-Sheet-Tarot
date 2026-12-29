from decimal import Decimal
from enum import StrEnum
from typing import Self

from pydantic import Field, StrictBool, model_validator

from tarot.schemas.base import TarotModel
from tarot.schemas.extraction import Evidence
from tarot.schemas.scoring import NonEmpty
from tarot.schemas.status import Status


class DealTermName(StrEnum):
    company_name = "company_name"
    round = "round"
    series = "series"
    invested = "invested"
    pre_money = "pre_money"
    post_money = "post_money"
    share_price = "share_price"
    shares_purchased = "shares_purchased"
    fully_diluted_shares = "fully_diluted_shares"


MONEY_TERMS = frozenset(
    {
        DealTermName.invested,
        DealTermName.pre_money,
        DealTermName.post_money,
        DealTermName.share_price,
    }
)
SHARE_TERMS = frozenset({DealTermName.shares_purchased, DealTermName.fully_diluted_shares})


class StatedValue(TarotModel):
    value: NonEmpty = Field(description="Amounts are plain decimal digits")
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    evidence: Evidence | None = Field(
        default=None, description="Null only when the user typed the value"
    )


class DealTerm(TarotModel):
    status: Status
    stated: StatedValue | None = None
    candidates: tuple[StatedValue, ...] = Field(
        default=(), description="Every value found, when the document does not settle on one"
    )
    user_supplied: StrictBool = Field(default=False, description="The user typed this value")
    user_confirmed: StrictBool = Field(
        default=False, description="The user chose this value from those in the document"
    )
    reason: str | None = None

    @model_validator(mode="after")
    def _status_matches_content(self) -> Self:
        if (self.status is Status.ok) != (self.stated is not None):
            raise ValueError("a term has a value if and only if it is ok")
        if self.stated and (self.stated.evidence is None) != self.user_supplied:
            raise ValueError("a value has a quote unless the user supplied it")
        if self.user_confirmed and (self.stated is None or self.user_supplied):
            raise ValueError("a confirmed value has a quote from the document")
        if any(candidate.evidence is None for candidate in self.candidates):
            raise ValueError("a candidate comes from the document, so it has a quote")
        if self.status is Status.conflict_detected and len(self.candidates) < 2:
            raise ValueError("a conflict needs two values")
        return self


class ValuationConflict(TarotModel):
    pre_money: Decimal
    invested: Decimal
    stated_post_money: Decimal
    computed_post_money: Decimal


class DealTerms(TarotModel):
    document_id: str = Field(min_length=1)
    status: Status
    terms: dict[DealTermName, DealTerm]
    missing: tuple[DealTermName, ...] = Field(
        description="Every value that the user still has to give, choose or correct"
    )
    conflict: ValuationConflict | None = None
    ownership: Decimal | None = Field(
        default=None, description="Share of the company bought in this round, computed by code"
    )
    ownership_reason: str | None = None

    @model_validator(mode="after")
    def _is_complete(self) -> Self:
        if self.terms.keys() != set(DealTermName):
            raise ValueError("every deal term needs an entry")
        if (self.ownership is None) != (self.ownership_reason is not None):
            raise ValueError("ownership is either computed or has a reason")
        return self

    def amount(self, name: DealTermName) -> Decimal | None:
        stated = self.terms[name].stated
        return Decimal(stated.value) if stated else None
