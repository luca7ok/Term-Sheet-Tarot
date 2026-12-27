from decimal import Decimal
from fractions import Fraction
from typing import Annotated, Self

from pydantic import (
    BeforeValidator,
    Field,
    StrictBool,
    StrictInt,
    ValidationInfo,
    model_validator,
)

from tarot.schemas.base import TarotModel

NonEmpty = Annotated[str, Field(min_length=1, pattern=r"\S")]


def _exact_money(value: object, info: ValidationInfo) -> object:
    # the JSON parser may already have rounded a number, so only a string is exact
    if not isinstance(value, str if info.mode == "json" else Decimal):
        raise ValueError("Input should be an instance of Decimal, or a string in JSON")
    return value


# every use sets its own ge: a second ge on the same field can silently replace the first
Money = Annotated[
    Decimal,
    Field(le=10**15, decimal_places=6, allow_inf_nan=False),
    BeforeValidator(_exact_money),
]
Payouts = Annotated[dict[NonEmpty, Annotated[Money, Field(ge=0)]], Field(min_length=1)]


class RuleResult(TarotModel):
    score: int = Field(ge=0, le=100, strict=True)
    fired: tuple[tuple[NonEmpty, StrictInt], ...] = Field(min_length=1)
    # rules whose condition is "true"; W1-01 derives them from the rules file, not visible here
    base_rule_ids: tuple[NonEmpty, ...] = Field(min_length=1)
    deviations: tuple[str, ...]  # every difference from the benchmark, in either direction
    worse_than_benchmark: StrictBool
    rules_version: NonEmpty

    @model_validator(mode="after")
    def _result_matches_fired(self) -> Self:
        fired_ids = [rule_id for rule_id, _ in self.fired]
        for ids in (fired_ids, self.base_rule_ids):
            if len(set(ids)) != len(ids):
                raise ValueError("rule ids must not repeat")
        score = max(0, min(100, sum(pts for _, pts in self.fired)))
        if self.score != score:
            raise ValueError(f"score must be {score} for the fired rules")
        missing = set(self.base_rule_ids) - set(fired_ids)
        if missing:  # a base rule always fires, so this is a wrong id
            raise ValueError(f"base rules {sorted(missing)} did not fire")
        worse = any(pts > 0 and rule_id not in self.base_rule_ids for rule_id, pts in self.fired)
        if self.worse_than_benchmark != worse:
            raise ValueError(f"worse_than_benchmark must be {worse} for the fired rules")
        return self


class PayoutResult(TarotModel):
    """Payouts keyed by holder class; each set sums to exit_value exactly.

    The producer (W1-02) must round to at most 6 decimal places and allocate any remainder to a
    holder class.
    """

    exit_value: Money = Field(ge=0)
    payouts: Payouts
    benchmark_payouts: Payouts
    difference: dict[
        NonEmpty, Annotated[Money, Field(ge=-(10**15))]
    ]  # payouts minus benchmark_payouts

    @model_validator(mode="after")
    def _money_is_conserved(self) -> Self:
        if not self.payouts.keys() == self.benchmark_payouts.keys() == self.difference.keys():
            raise ValueError("payouts, benchmark and difference need the same holder classes")
        # Fraction, because Decimal arithmetic rounds to the caller's context precision
        for name in ("payouts", "benchmark_payouts"):
            if sum(map(Fraction, getattr(self, name).values())) != Fraction(self.exit_value):
                raise ValueError(f"{name} must sum to exit_value ({self.exit_value})")
        for holder, paid in self.payouts.items():
            exact = Fraction(paid) - Fraction(self.benchmark_payouts[holder])
            if Fraction(self.difference[holder]) != exact:
                raise ValueError(f"difference for {holder!r} must be payout minus benchmark")
        return self
