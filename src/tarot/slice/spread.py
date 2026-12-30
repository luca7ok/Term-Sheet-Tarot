import math
from collections.abc import Iterable
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Self

import yaml
from pydantic import Field, model_validator

from tarot.ontology.clauses import ClauseType
from tarot.schemas.base import TarotModel
from tarot.schemas.company import MIN_KPI_MONTHS
from tarot.schemas.forecast import QuantileForecast
from tarot.schemas.reading import (
    ClauseCard,
    FutureCard,
    InsufficientData,
    RunwayMonths,
    ScoredClause,
    Spread,
)
from tarot.schemas.scoring import NonEmpty
from tarot.slice.cards import Domain, card_for
from tarot.slice.rules import RULES_DIR

Count = Annotated[int, Field(ge=1, strict=True)]

POSITIONS: dict[Domain, tuple[ClauseType, ...]] = {
    Domain.economics: (ClauseType.liquidation_preference, ClauseType.anti_dilution),
    Domain.control: (
        ClauseType.board_composition,
        ClauseType.drag_along,
        ClauseType.protective_provisions,
    ),
}


class FutureRules(TarotModel):
    version: NonEmpty
    series_id: NonEmpty
    forecast_quarters: Count
    min_kpi_months: Count
    runway_horizon_months: Count
    compare_decimals: Annotated[int, Field(ge=0, strict=True)]

    @model_validator(mode="after")
    def _kpi_threshold_matches_the_kpi_sheet(self) -> Self:
        if self.min_kpi_months != MIN_KPI_MONTHS:
            raise ValueError(
                f"min_kpi_months must be {MIN_KPI_MONTHS}, the threshold of a KPI sheet"
            )
        return self


def load_future_rules(path: Path) -> FutureRules:
    return FutureRules.model_validate(yaml.safe_load(path.read_bytes()))


FUTURE = load_future_rules(RULES_DIR / "future_card.yaml")


def _half_up(value: Fraction) -> int:
    return math.floor(value + Fraction(1, 2))


def _compared(value: float | Fraction) -> Fraction:
    unit = 10**FUTURE.compare_decimals
    return Fraction(_half_up(Fraction(value) * unit), unit)


def _runway_score(months: RunwayMonths) -> Fraction:
    if months == "beyond_horizon":
        return Fraction(0)
    return 100 * max(Fraction(0), 1 - Fraction(months, FUTURE.runway_horizon_months))


def _future(
    forecast: QuantileForecast | None, kpi_months: int | None, runway_months: RunwayMonths | None
) -> FutureCard | InsufficientData:
    if forecast is None:
        return InsufficientData(reason=f"there is no {FUTURE.series_id} forecast")
    if forecast.series_id != FUTURE.series_id:
        raise ValueError(f"the Future card needs {FUTURE.series_id}, not {forecast.series_id}")
    ahead = forecast.quarters[: FUTURE.forecast_quarters]
    if len(ahead) < FUTURE.forecast_quarters:
        return InsufficientData(
            reason=f"the {FUTURE.series_id} forecast covers {len(ahead)} of the"
            f" {FUTURE.forecast_quarters} quarters needed"
        )
    median = forecast.levels.index(0.5)
    expected = _compared(sum(Fraction(q.quantiles[median]) for q in ahead) / len(ahead))
    past = [_compared(point.value) for point in forecast.history]
    below = sum(value < expected for value in past)
    market = Fraction(100 * below, len(past))
    runway = None if runway_months is None else _runway_score(runway_months)
    market_only = None
    if runway is None and kpi_months is None:
        market_only = "Market-only forecast (no KPI sheet)."
    elif runway is None and kpi_months is not None and kpi_months < FUTURE.min_kpi_months:
        market_only = "Market-only forecast (insufficient KPI history)."
    elif runway is None:
        market_only = "Market-only forecast (no runway forecast)."
    score = _half_up(market if runway is None else (market + runway) / 2)
    return FutureCard(
        card=card_for("future", score, worse_than_benchmark=False),
        score=score,
        series_id=forecast.series_id,
        forecast=float(expected),
        forecast_quarters=tuple(q.quarter for q in ahead),
        quarters_below=below,
        quarters_counted=len(past),
        market_score=float(market),
        runway_months=runway_months,
        runway_score=None if runway is None else float(runway),
        market_only=market_only,
    )


def _clause_card(domain: Domain, clauses: list[ScoredClause]) -> ClauseCard | InsufficientData:
    order = POSITIONS[domain]
    own = [clause for clause in clauses if clause.clause_type in order]
    candidates = [(clause, clause.result) for clause in own if clause.result is not None]
    held = tuple(sorted(clause.clause_id for clause in own if clause.result is None))
    if not own:
        return InsufficientData(reason=f"no {domain} clause was found")
    if not candidates:
        statuses = "; ".join(sorted(f"{clause.clause_id} is {clause.status}" for clause in own))
        return InsufficientData(reason=f"no scored {domain} clause: {statuses}", held=held)
    clause, result = min(
        candidates,
        key=lambda item: (-item[1].score, order.index(item[0].clause_type), item[0].clause_id),
    )
    return ClauseCard(
        card=card_for(domain, result.score, result.worse_than_benchmark),
        score=result.score,
        clause_id=clause.clause_id,
        clause_type=clause.clause_type,
        worse_than_benchmark=result.worse_than_benchmark,
        held=held,
    )


def draw_spread(
    clauses: Iterable[ScoredClause],
    patterns: Iterable[str],
    forecast: QuantileForecast | None,
    kpi_months: int | None = None,
    runway_months: RunwayMonths | None = None,
    not_checked: Iterable[str] = (),
) -> Spread:
    if runway_months is not None and (kpi_months is None or kpi_months < FUTURE.min_kpi_months):
        had = "no KPI sheet" if kpi_months is None else f"{kpi_months} months"
        raise ValueError(
            f"a runway needs {FUTURE.min_kpi_months} or more months of KPIs, not {had}"
        )
    scored = list(clauses)
    return Spread(
        economics=_clause_card(Domain.economics, scored),
        control=_clause_card(Domain.control, scored),
        future=_future(forecast, kpi_months, runway_months),
        patterns=tuple(sorted(set(patterns))),
        not_checked=tuple(sorted(set(not_checked))),
        future_rules_version=FUTURE.version,
    )
