import math
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Self

import yaml
from pydantic import Field, model_validator

from tarot.schemas.base import TarotModel
from tarot.schemas.reading import Card, Orientation, Suit
from tarot.schemas.scoring import NonEmpty

# shortcut: found from the repo checkout, ship rules/ as package data when a wheel is needed
_MAPPING_PATH = Path(__file__).parents[3] / "rules" / "card_mapping.yaml"


class Domain(StrEnum):
    economics = "economics"
    control = "control"
    future = "future"


class RankScale(TarotModel):
    step: Annotated[int, Field(ge=1, strict=True)]
    min: Annotated[int, Field(ge=1, strict=True)]
    max: Annotated[int, Field(le=10, strict=True)]

    @model_validator(mode="after")
    def _limits_are_ordered(self) -> Self:
        if self.min > self.max:
            raise ValueError("rank min must not be above max")
        return self


class CardMapping(TarotModel):
    version: NonEmpty
    suits: dict[Domain, Suit]
    rank: RankScale
    reversed_at: Annotated[int, Field(ge=0, le=100, strict=True)]

    @model_validator(mode="after")
    def _each_domain_has_its_own_suit(self) -> Self:
        if self.suits.keys() != set(Domain):
            raise ValueError(f"suits must have exactly the domains {', '.join(Domain)}")
        if len(set(self.suits.values())) != len(self.suits):
            raise ValueError("each domain needs its own suit")
        return self


def load_card_mapping(path: Path) -> CardMapping:
    return CardMapping.model_validate(yaml.safe_load(path.read_bytes()))


_MAPPING = load_card_mapping(_MAPPING_PATH)


def card_for(domain: str, score: int, worse_than_benchmark: bool) -> Card:
    if not 0 <= score <= 100:
        raise ValueError(f"score must be from 0 to 100, not {score}")
    scale = _MAPPING.rank
    is_reversed = worse_than_benchmark or score >= _MAPPING.reversed_at
    return Card(
        suit=_MAPPING.suits[Domain(domain)],
        rank=max(scale.min, min(scale.max, math.ceil(score / scale.step))),
        orientation=Orientation.reversed if is_reversed else Orientation.upright,
    )


def card_name(card: Card) -> str:
    rank = "Ace" if card.rank == 1 else str(card.rank)
    return f"{rank} of {card.suit.capitalize()}, {card.orientation}"
