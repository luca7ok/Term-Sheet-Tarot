import re
from decimal import Decimal

from tarot.ontology.clauses import BENCHMARK
from tarot.schemas.extraction import DividendsIncluded, ExtractedClause, StatedSeniority
from tarot.schemas.reading import (
    AttributeSource,
    BenchmarkSource,
    Claim,
    FactSheet,
    Paragraph,
    PayoutSource,
    RuleSource,
)
from tarot.schemas.scoring import PayoutResult, RuleResult
from tarot.simulation.payout import COMMON, preferred_holder
from tarot.slice.cards import Domain, card_for, card_name

_SENIORITY = {
    StatedSeniority.senior_to_common: "is paid before common stock",
    StatedSeniority.senior_to_prior_preferred: "is paid before earlier series of preferred stock",
    StatedSeniority.pari_passu_with_preferred: "ranks equally with other preferred stock",
    StatedSeniority.junior_to_prior_preferred: "is paid after earlier series of preferred stock",
}
_DIVIDENDS = {
    DividendsIncluded.none: "does not include dividends",
    DividendsIncluded.declared_unpaid_only: "includes declared but unpaid dividends",
    DividendsIncluded.cumulative: "includes cumulative dividends",
}
# a series name is copied from the untrusted document, so only a plain one may enter a sentence
PLAIN_SERIES = re.compile(
    r"Series (Seed|[A-Z]{1,2})(-?\d{1,2})?( Preferred( Stock)?)?", re.IGNORECASE
)


SUPPLIED_BY_YOU = "supplied by you"
CONFIRMED_BY_YOU = "confirmed by you"
LEFT_OUT_BY_YOU = "left out by you"
HAS_A_SERIES_NAME = "The preferred stock has a series name"
YOU_SAID_NO_CAP = "you said the document states no cap"


def origin(clause: ExtractedClause, name: str) -> str | None:
    if name in clause.user_supplied:
        return SUPPLIED_BY_YOU
    if name in clause.user_left_out:
        return LEFT_OUT_BY_YOU
    return CONFIRMED_BY_YOU if name in clause.user_confirmed else None


def build_fact_sheet(
    clause: ExtractedClause, rule_result: RuleResult, payout: PayoutResult | None = None
) -> FactSheet:
    holder = preferred_holder(clause)
    if payout is not None and holder not in payout.payouts:
        raise ValueError(f"the payout has no figures for {holder!r}")
    benchmark = BENCHMARK[clause.clause_type]
    deviations = {
        name
        for name in ("multiple", "participating")
        if getattr(clause.attributes, name) != getattr(benchmark, name)
    }
    if deviations != set(rule_result.deviations):
        raise ValueError("the rule result does not match the clause's terms")
    card = card_for(Domain.economics, rule_result.score, rule_result.worse_than_benchmark)
    return FactSheet(clause=clause, rule_result=rule_result, card=card, payout=payout)


def render_template(sheet: FactSheet) -> Paragraph:
    claims = _result_claims(sheet) + _term_claims(sheet.clause)
    if sheet.payout is not None:
        claims += _payout_claims(sheet.payout)
    return Paragraph(claims=tuple(claims), is_fallback=True)


def _result_claims(sheet: FactSheet) -> list[Claim]:
    source = RuleSource(rule_id=sheet.rule_result.base_rule_ids[0])
    return [
        Claim(text=f"This clause draws the {card_name(sheet.card)}.", source=source),
        Claim(text=f"The risk score is {sheet.rule_result.score}.", source=source),
    ]


def _term_claims(clause: ExtractedClause) -> list[Claim]:
    terms = clause.attributes.model_dump()
    multiple = _number(terms["multiple"])
    benchmark = BENCHMARK[clause.clause_type].model_dump()
    cap = terms["participation_cap_multiple"]

    def attribute(name: str, text: str, more: str = "") -> Claim:
        source = origin(clause, name)
        said = f"{text}, {source}" if source else text
        return Claim(text=f"{said}{more}.", source=AttributeSource(name=name))

    claims = []
    if "series" in clause.user_supplied:
        is_plain = clause.series and PLAIN_SERIES.fullmatch(clause.series)
        name = f"The series name is {clause.series}" if is_plain else HAS_A_SERIES_NAME
        claims.append(attribute("series", name))
    claims += [
        attribute(
            "multiple",
            f"The liquidation preference is {multiple}x the original issue price",
        ),
        Claim(
            text=f"The benchmark liquidation preference is {_number(benchmark['multiple'])}x.",
            source=BenchmarkSource(key="multiple"),
        ),
    ]
    no_cap = ""
    if not terms["participating"]:
        participation = "non-participating"
    elif "participation_cap_multiple" in clause.user_left_out:
        participation, no_cap = "participating", f"; {YOU_SAID_NO_CAP}"
    elif cap is None:
        participation, no_cap = "participating", "; no cap on participation was found"
    else:
        participation = "participating"
    claims.append(attribute("participating", f"The preferred stock is {participation}", no_cap))
    if cap is not None:
        limit = f"{_number(cap)}x the original issue price"
        text = f"With participation, total proceeds are capped at {limit}"
        claims.append(attribute("participation_cap_multiple", text))
    if terms["seniority"] is not None:
        text = f"The preferred stock {_SENIORITY[terms['seniority']]}"
        claims.append(attribute("seniority", text))
    if terms["dividends_included"] is not None:
        text = f"The preference {_DIVIDENDS[terms['dividends_included']]}"
        claims.append(attribute("dividends_included", text))
    if terms["original_issue_price"] is not None:
        text = f"The original issue price is {_number(terms['original_issue_price'])} per share"
        claims.append(attribute("original_issue_price", text))
    return claims


def _payout_claims(payout: PayoutResult) -> list[Claim]:
    claims = [
        Claim(
            text=f"The simulated exit value is {_number(payout.exit_value)}.",
            source=PayoutSource(figure="exit_value"),
        )
    ]
    for holder, paid in payout.payouts.items():
        benchmark, difference = payout.benchmark_payouts[holder], payout.difference[holder]
        name = _holder_name(holder)
        claims += [
            Claim(
                text=f"In this simulation, {name} receives {_number(paid)}.",
                source=PayoutSource(figure="payouts", holder=holder),
            ),
            Claim(
                text=f"Under the benchmark, {name} receives {_number(benchmark)}.",
                source=PayoutSource(figure="benchmark_payouts", holder=holder),
            ),
            Claim(
                text=f"The difference from the benchmark for {name} is {_number(difference)}.",
                source=PayoutSource(figure="difference", holder=holder),
            ),
        ]
    return claims


def _holder_name(holder: str) -> str:
    is_plain = holder == COMMON or PLAIN_SERIES.fullmatch(holder)
    return holder if is_plain else "the preferred stock"


def _number(value: float | Decimal) -> str:
    text = f"{Decimal(str(value)):,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text
