from decimal import ROUND_DOWN, Context, Decimal, localcontext

from pydantic import Field

from tarot.schemas.base import TarotModel
from tarot.schemas.extraction import DividendsIncluded, ExtractedClause
from tarot.schemas.scoring import Money, PayoutResult
from tarot.schemas.status import Status

COMMON = "common"
MICRO = Decimal("0.000001")


class _Deal(TarotModel):
    exit_value: Money = Field(ge=0)
    invested: Money = Field(ge=0)
    ownership: Decimal = Field(ge=0, le=1, strict=True)


def preferred_holder(clause: ExtractedClause) -> str:
    series = "preferred" if clause.series is None else clause.series
    if series.strip().lower() in ("", COMMON):
        raise ValueError(f"series name {series!r} must not be blank or common")
    return series


def simulate_payout(
    clause: ExtractedClause, exit_value: Decimal, invested: Decimal, ownership: Decimal
) -> PayoutResult:
    terms = clause.liquidation_terms()
    if clause.status is not Status.ok:
        raise ValueError(f"clause status must be ok, not {clause.status}")
    if terms.multiple is None:
        raise ValueError("multiple is not stated")
    if terms.participating is None:
        raise ValueError("participating is not stated")
    if terms.dividends_included is DividendsIncluded.cumulative:
        raise ValueError("cumulative dividends need an accrued amount, which is not an input")
    series = preferred_holder(clause)
    _Deal(exit_value=exit_value, invested=invested, ownership=ownership)
    with localcontext(Context(prec=100, rounding=ROUND_DOWN)):
        # unary plus turns an input of -0 into 0
        exit_value, invested, ownership = +exit_value, +invested, +ownership
        converted = ownership * exit_value
        held = min(exit_value, Decimal(str(terms.multiple)) * invested)
        if terms.participating:
            held += ownership * (exit_value - held)
            if terms.participation_cap_multiple is not None:
                held = min(held, Decimal(str(terms.participation_cap_multiple)) * invested)
        paid = max(held, converted).quantize(MICRO)
        benchmark = max(min(exit_value, invested), converted).quantize(MICRO)
        return PayoutResult(
            exit_value=exit_value,
            payouts={series: paid, COMMON: exit_value - paid},
            benchmark_payouts={series: benchmark, COMMON: exit_value - benchmark},
            difference={series: paid - benchmark, COMMON: benchmark - paid},
        )
