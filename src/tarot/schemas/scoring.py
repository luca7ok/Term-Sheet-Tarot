from decimal import Decimal
from fractions import Fraction
from typing import Annotated, Self

from pydantic import Field, StrictBool, StrictInt, model_validator

from tarot.schemas.base import TarotModel

Money = Annotated[Decimal, Field(strict=True, allow_inf_nan=False)]
Payouts = Annotated[dict[str, Annotated[Money, Field(ge=0)]], Field(min_length=1)]


class RuleResult(TarotModel):
    score: int = Field(ge=0, le=100, strict=True)
    fired: tuple[tuple[str, StrictInt], ...]
    base_rule_ids: tuple[str, ...]  # rules whose condition is "true"; no default, so never omitted
    deviations: tuple[str, ...]  # every difference from the benchmark, in either direction
    worse_than_benchmark: StrictBool
    rules_version: str = Field(min_length=1)

    @model_validator(mode="after")
    def _worse_matches_fired(self) -> Self:
        missing = set(self.base_rule_ids) - {rule_id for rule_id, _ in self.fired}
        if missing:  # a base rule always fires, so this is a wrong id
            raise ValueError(f"base rules {sorted(missing)} did not fire")
        worse = any(pts > 0 and rule_id not in self.base_rule_ids for rule_id, pts in self.fired)
        if self.worse_than_benchmark != worse:
            raise ValueError(f"worse_than_benchmark must be {worse} for the fired rules")
        return self


class PayoutResult(TarotModel):
    """Payouts keyed by holder class; each set sums to exit_value exactly.

    The producer (W1-02) must allocate any rounding remainder to a holder class.
    """

    exit_value: Money = Field(ge=0)
    payouts: Payouts
    benchmark_payouts: Payouts
    difference: dict[str, Money]  # payouts minus benchmark_payouts

    @model_validator(mode="after")
    def _money_is_conserved(self) -> Self:
        if not self.payouts.keys() == self.benchmark_payouts.keys() == self.difference.keys():
            raise ValueError("payouts, benchmark and difference need the same holder classes")
        # Fraction, because Decimal sums round at 28 digits
        for name in ("payouts", "benchmark_payouts"):
            if sum(map(Fraction, getattr(self, name).values())) != Fraction(self.exit_value):
                raise ValueError(f"{name} must sum to exit_value ({self.exit_value})")
        for holder, paid in self.payouts.items():
            exact = Fraction(paid) - Fraction(self.benchmark_payouts[holder])
            if Fraction(self.difference[holder]) != exact:
                raise ValueError(f"difference for {holder!r} must be payout minus benchmark")
        return self
