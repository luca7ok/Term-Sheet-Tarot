"""Pure helpers that turn a run trace and W2-21 deal terms into payout context and results."""

import json
from collections.abc import Callable
from decimal import ROUND_CEILING, ROUND_DOWN, Context, Decimal, InvalidOperation, localcontext
from typing import Annotated, NamedTuple

from pydantic import Field, TypeAdapter, ValidationError

from tarot.api.models import PayoutContext, PayoutResponse
from tarot.ontology import ClauseType
from tarot.schemas import Status, TraceRecord
from tarot.schemas.deal import DealTermName, DealTerms
from tarot.schemas.extraction import DividendsIncluded, ExtractedClause, StatedSeniority
from tarot.schemas.scoring import Money
from tarot.simulation.payout import MICRO, preferred_holder, simulate_payout
from tarot.slice.confirm import Choice, ChoiceRejected, settle
from tarot.slice.deal import Choice as DealChoice
from tarot.slice.deal import DealRejected, other_series, supply, typed_value

_EXIT_VALUE: TypeAdapter[Decimal] = TypeAdapter(Annotated[Money, Field(ge=0)])
_CHOICE: TypeAdapter[Choice] = TypeAdapter(Choice)
_MONEY_MAX = Decimal(10**15)
_DEFAULT_MAX = Decimal(1_000_000)
_OTHER_PREFERRED = "other preferred stock shares the exit, and its terms are not simulated"
_PAYOUT_TERMS = (DealTermName.invested, DealTermName.pre_money, DealTermName.post_money)
_VALUATION_TERMS = (DealTermName.pre_money, DealTermName.post_money)


class _Prepared(NamedTuple):
    clause: ExtractedClause | None
    has_deal_terms: bool
    status: Status
    reason: str | None
    missing: tuple[DealTermName, ...] = ()
    invested: Decimal | None = None
    ownership: Decimal | None = None
    currency: str | None = None


def parse_exit_value(raw: str) -> Decimal:
    """Parse an exact exit value string and reject negative, NaN/Inf, or out-of-range values."""
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise ValueError(f"exit_value: {raw!r} is not a number") from error
    try:
        return _EXIT_VALUE.validate_python(value)
    except ValidationError as error:
        raise ValueError(f"exit_value: {error.errors()[0]['msg']}") from error


def _plain(value: Decimal) -> Decimal:
    zero_clean = +value
    if zero_clean.is_zero():
        return Decimal(0)
    return Decimal(format(zero_clean.normalize(), "f"))


def _newest_extraction(records: list[TraceRecord]) -> dict[str, TraceRecord]:
    newest: dict[str, TraceRecord] = {}
    for record in records:
        if record.step == "extract" and record.clause_id is not None:
            if record.clause_id in newest:
                newest = {}
            newest[record.clause_id] = record
    return newest


def _is_sole_series(newest: dict[str, TraceRecord]) -> bool:
    return (
        sum(
            record.output.get("clause_type") == ClauseType.liquidation_preference
            for record in newest.values()
        )
        == 1
    )


def _read_deal(records: list[TraceRecord]) -> DealTerms | None:
    extracted: DealTerms | None = None
    choices: list[DealChoice] = []
    for record in records:
        if record.step == "extract_deal_terms":
            extracted = DealTerms.model_validate_json(json.dumps(record.output["deal"]))
            choices = []
        elif record.step == "supply_deal_term" and extracted is not None:
            name = DealTermName(str(record.input["name"]))
            value = str(record.input["value"])
            currency = record.input["currency"]
            typed = typed_value(extracted, name, value, str(currency) if currency else None)
            choices.append((name, typed))
    return supply(extracted, choices) if extracted is not None else None


def _load_clause(
    records: list[TraceRecord],
    newest: dict[str, TraceRecord],
    clause_id: str,
    load_text: Callable[[], str],
) -> ExtractedClause:
    extraction = newest[clause_id]
    clause = ExtractedClause.model_validate_json(json.dumps(extraction.output))
    after = records[records.index(extraction) + 1 :]
    choices = [
        _CHOICE.validate_python((record.input["attribute"], record.input["value"]))
        for record in after
        if record.step == "confirm_value" and record.clause_id == clause_id
    ]
    if not choices:
        return clause
    clause_type = extraction.output.get("clause_type")
    others = [
        ExtractedClause.model_validate_json(json.dumps(record.output))
        for other_id, record in newest.items()
        if other_id != clause_id
        and record.output.get("clause_type") == clause_type
        and "attributes" in record.output
    ]
    return settle(clause, choices, load_text(), others)


def _clause_block_reason(clause: ExtractedClause) -> str | None:
    if clause.status is not Status.ok:
        return f"clause status must be ok, not {clause.status}"
    terms = clause.liquidation_terms()
    if terms.multiple is None:
        return "multiple is not stated"
    if terms.participating is None:
        return "participating is not stated"
    if terms.dividends_included is DividendsIncluded.cumulative:
        return "cumulative dividends need an accrued amount, which is not an input"
    try:
        preferred_holder(clause)
    except ValueError as error:
        return str(error)
    return None


def _missing_for_payout(deal: DealTerms) -> tuple[DealTermName, ...]:
    if deal.conflict is not None:
        return _PAYOUT_TERMS
    needed: list[DealTermName] = []
    if deal.terms[DealTermName.invested].stated is None or DealTermName.invested in deal.missing:
        needed.append(DealTermName.invested)
    if deal.ownership is None:
        for name in _VALUATION_TERMS:
            if name in deal.missing and name not in needed:
                needed.append(name)
    return tuple(needed)


def _prepare(
    records: list[TraceRecord],
    clause_id: str,
    load_text: Callable[[], str],
) -> _Prepared | None:
    newest = _newest_extraction(records)
    if clause_id not in newest:
        return None
    try:
        clause = _load_clause(records, newest, clause_id, load_text)
    except (ChoiceRejected, KeyError, ValidationError, ValueError) as error:
        return _Prepared(None, False, Status.needs_review, str(error))
    try:
        deal = _read_deal(records)
    except (DealRejected, KeyError, ValidationError, ValueError) as error:
        return _Prepared(clause, True, Status.needs_review, f"deal terms are not valid: {error}")
    has_deal = deal is not None
    if clause.status is not Status.ok:
        return _Prepared(clause, has_deal, clause.status, _clause_block_reason(clause))
    if not _is_sole_series(newest) or clause.liquidation_terms().seniority not in (
        None,
        StatedSeniority.senior_to_common,
    ):
        return _Prepared(clause, has_deal, Status.needs_review, _OTHER_PREFERRED)
    if (clause_reason := _clause_block_reason(clause)) is not None:
        return _Prepared(clause, has_deal, Status.needs_review, clause_reason)
    if deal is None:
        return _Prepared(
            clause,
            False,
            Status.missing_evidence,
            "deal terms have not been read yet",
            missing=_PAYOUT_TERMS,
        )
    if other := other_series(deal, clause.series):
        return _Prepared(
            clause,
            True,
            Status.missing_evidence,
            f"the deal terms are about {other}, and this clause is about {clause.series}",
        )
    invested_term = deal.terms[DealTermName.invested].stated
    invested_value = Decimal(invested_term.value) if invested_term is not None else None
    currency = invested_term.currency if invested_term is not None else None
    missing = _missing_for_payout(deal)
    if invested_term is None or DealTermName.invested in deal.missing:
        return _Prepared(
            clause,
            True,
            Status.missing_evidence,
            deal.terms[DealTermName.invested].reason or "the invested amount is not settled",
            missing=missing,
            invested=invested_value,
            currency=currency,
        )
    if deal.ownership is None:
        return _Prepared(
            clause,
            True,
            Status.missing_evidence,
            deal.ownership_reason,
            missing=missing,
            invested=invested_value,
            currency=currency,
        )
    return _Prepared(
        clause,
        True,
        Status.ok,
        None,
        invested=invested_value,
        ownership=deal.ownership,
        currency=currency,
    )


def _conversion_point(multiple: Decimal, invested: Decimal, ownership: Decimal) -> Decimal | None:
    if invested <= 0 or ownership <= 0:
        return None
    with localcontext(Context(prec=100, rounding=ROUND_DOWN)):
        point = (multiple * invested / ownership).quantize(MICRO)
    return _plain(point) if point <= _MONEY_MAX else None


def _slider_bounds(
    invested: Decimal,
    conversion_point: Decimal | None,
    benchmark_point: Decimal | None,
) -> tuple[Decimal, Decimal, Decimal]:
    candidates = [invested * 5, _DEFAULT_MAX if invested <= 0 else Decimal(1)]
    if conversion_point is not None:
        candidates.append(conversion_point)
    if benchmark_point is not None:
        candidates.append(benchmark_point)
    anchor = max(candidates)
    with localcontext(Context(prec=100, rounding=ROUND_CEILING)):
        raw_max = min(_MONEY_MAX, anchor * Decimal("1.25"))
        step = max(MICRO, Decimal(10) ** (raw_max.adjusted() - 2))
        max_exit = (raw_max / step).to_integral_value(rounding=ROUND_CEILING) * step
        max_exit = min(_MONEY_MAX, max(step, max_exit))
    return Decimal(0), _plain(max_exit), _plain(step)


def build_payout_context(
    run_id: str,
    clause_id: str,
    records: list[TraceRecord],
    load_text: Callable[[], str],
) -> PayoutContext | None:
    prepared = _prepare(records, clause_id, load_text)
    if prepared is None:
        return None
    if prepared.status is not Status.ok or prepared.clause is None:
        return PayoutContext(
            run_id=run_id,
            clause_id=clause_id,
            status=prepared.status,
            has_deal_terms=prepared.has_deal_terms,
            reason=prepared.reason,
            missing=prepared.missing,
            invested=_plain(prepared.invested) if prepared.invested is not None else None,
            ownership=_plain(prepared.ownership) if prepared.ownership is not None else None,
            currency=prepared.currency,
        )
    assert prepared.invested is not None and prepared.ownership is not None
    terms = prepared.clause.liquidation_terms()
    assert terms.multiple is not None and terms.participating is not None
    if terms.participating:
        clause_point = (
            _conversion_point(
                Decimal(str(terms.participation_cap_multiple)),
                prepared.invested,
                prepared.ownership,
            )
            if terms.participation_cap_multiple is not None
            else None
        )
    else:
        clause_point = _conversion_point(
            Decimal(str(terms.multiple)), prepared.invested, prepared.ownership
        )
    benchmark_point = _conversion_point(Decimal(1), prepared.invested, prepared.ownership)
    min_exit, max_exit, step = _slider_bounds(prepared.invested, clause_point, benchmark_point)
    return PayoutContext(
        run_id=run_id,
        clause_id=clause_id,
        status=Status.ok,
        has_deal_terms=True,
        invested=_plain(prepared.invested),
        ownership=_plain(prepared.ownership),
        currency=prepared.currency,
        min_exit=min_exit,
        max_exit=max_exit,
        step=step,
        conversion_point=clause_point,
        benchmark_conversion_point=benchmark_point,
    )


def compute_payout(
    run_id: str,
    clause_id: str,
    exit_value: Decimal,
    records: list[TraceRecord],
    load_text: Callable[[], str],
) -> PayoutResponse | None:
    prepared = _prepare(records, clause_id, load_text)
    if prepared is None:
        return None
    if prepared.status is not Status.ok or prepared.clause is None:
        return PayoutResponse(
            run_id=run_id,
            clause_id=clause_id,
            status=prepared.status,
            reason=prepared.reason,
            currency=prepared.currency,
        )
    assert prepared.invested is not None and prepared.ownership is not None
    try:
        result = simulate_payout(prepared.clause, exit_value, prepared.invested, prepared.ownership)
    except ValueError as error:
        return PayoutResponse(
            run_id=run_id,
            clause_id=clause_id,
            status=Status.needs_review,
            reason=str(error),
            currency=prepared.currency,
        )
    return PayoutResponse(
        run_id=run_id,
        clause_id=clause_id,
        status=Status.ok,
        currency=prepared.currency,
        result=result,
    )
