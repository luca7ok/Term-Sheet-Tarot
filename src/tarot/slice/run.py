from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import ValidationError

from tarot import traces
from tarot.ingest.chunk import chunk
from tarot.ingest.ocr import review_ocr_numbers
from tarot.ingest.parse import PAGE_IMAGE_FOLDER
from tarot.ingest.second_reader import compare_ocr_numbers, stored_page_reader
from tarot.llm import LlmClient, LlmError
from tarot.mcp_server.server import Deps
from tarot.policy import Policy, PolicyResult, PolicyServiceError
from tarot.retention import append_trace
from tarot.schemas import Span, Status, TarotModel, TraceRecord, sha256_hex
from tarot.schemas.extraction import ClauseSpan, ExtractedClause, StatedSeniority
from tarot.schemas.ocr import OcrReading
from tarot.schemas.reading import CheckFailure, FactSheet, Paragraph
from tarot.simulation.payout import simulate_payout
from tarot.slice.explain import build_fact_sheet, render_template
from tarot.slice.locate import extract_document
from tarot.slice.rules import RuleError, load_rules, score_clause
from tarot.slice.verify import Compose, compose_verified, verify_paragraph

# shortcut: found from the repo checkout, ship rules/ as package data when a wheel is needed
_RULES = load_rules(Path(__file__).parents[3] / "rules" / "liquidation_preference.yaml")
_NO_DEAL = "Payout skipped: exit value, invested amount and ownership are all needed"
_AMBIGUOUS_DEAL = (
    "Payout skipped: the filing has several clauses, the deal numbers do not say which"
)
_OTHER_PREFERRED = (
    "Payout skipped: other preferred stock shares the exit, and its terms are not simulated"
)
_UNNAMED_TERMS = "Check by hand: the filing also states terms without naming a series"
_POLICY_DOWN = "policy check unavailable"
_OUTPUT_POLICIES = (Policy.legal_advice, Policy.alarmism)


class Deal(NamedTuple):
    exit_value: Decimal
    invested: Decimal
    ownership: Decimal


class ClauseReading(TarotModel):
    clause: ExtractedClause
    status: Status
    conflict_quotes: tuple[tuple[Span, str], ...] = ()
    sheet: FactSheet | None = None
    paragraph: Paragraph | None = None
    notes: tuple[str, ...] = ()


class _Composed(NamedTuple):
    paragraph: Paragraph | None = None
    trace_error: str | None = None
    withheld_reason: str | None = None


def _reason(error: ValueError) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors())
    return str(error)


def _compose_template(sheet: FactSheet, failures: tuple[CheckFailure, ...]) -> Paragraph:
    return render_template(sheet)


def _compose(
    sheet: FactSheet,
    document_text: str,
    compose: Compose,
    check_policy: Callable[[str, Policy], PolicyResult],
) -> _Composed:
    @cache
    def one_verdict_per_text(text: str) -> str | None:
        for policy in _OUTPUT_POLICIES:
            result = check_policy(text, policy)
            if result.flagged:
                return f"{policy} score {result.score}, threshold {result.threshold}"
        return None

    try:
        return _Composed(compose_verified(sheet, document_text, compose, one_verdict_per_text))
    except PolicyServiceError as error:
        return _Composed(trace_error=str(error), withheld_reason=_POLICY_DOWN)
    except (LlmError, ValueError) as error:
        composer_error = str(error)
    template = render_template(sheet)
    try:
        report = verify_paragraph(template, sheet, document_text, one_verdict_per_text)
    except PolicyServiceError as error:
        return _Composed(
            trace_error=f"{composer_error}; template: {error}", withheld_reason=_POLICY_DOWN
        )
    if report.passed:
        return _Composed(template, trace_error=composer_error)
    failure = report.failures[0]
    return _Composed(
        trace_error=f"{composer_error}; template: {failure.message}",
        withheld_reason=f"the template failed the {failure.check} check",
    )


def run_slice(
    document_id: str,
    run_id: str,
    deps: Deps,
    client: LlmClient,
    *,
    deal: Deal | None = None,
    compose: Compose = _compose_template,
    runs: Path = traces.RUNS,
) -> tuple[ClauseReading, ...]:
    parsed = deps.store.get(document_id)
    if parsed is None:
        raise ValueError(f"unknown document_id {document_id!r}: ingest it with this parser first")
    if traces.belongs_to_another_document(run_id, document_id, runs):
        raise ValueError(f"run {run_id!r} belongs to another document: use a new run_id")
    text_sha256 = sha256_hex(parsed.text)
    pages = parsed.document.pages
    read_again = (
        stored_page_reader(deps.upload_dir / PAGE_IMAGE_FOLDER, deps.second_ocr)
        if deps.second_ocr is not None
        else None
    )

    ocr_notes_of: dict[ClauseSpan, tuple[str, ...]] = {}
    ocr_readings_of: dict[ClauseSpan, tuple[OcrReading, ...]] = {}

    def check_ocr_numbers(clause: ExtractedClause) -> ExtractedClause:
        readings: tuple[OcrReading, ...] = ()
        if read_again is None:
            clause, notes = review_ocr_numbers(clause, pages)
        else:
            clause, notes, readings = compare_ocr_numbers(clause, parsed.text, pages, read_again)
        for span in clause.spans:
            ocr_notes_of[span], ocr_readings_of[span] = notes, readings
        return clause

    clauses = extract_document(
        parsed.text,
        chunk(parsed, deps.variant, deps.count_tokens),
        document_id=document_id,
        client=client,
        qdrant=deps.qdrant,
        embed=deps.embed,
        variant=deps.variant,
        check=check_ocr_numbers,
    )

    has_unnamed_terms = len(clauses) > 1 and any(c.series is None for c in clauses)
    shared_notes: tuple[str, ...] = (_UNNAMED_TERMS,) if has_unnamed_terms else ()

    def read_clause(clause: ExtractedClause) -> ClauseReading:
        ocr_notes = tuple(
            dict.fromkeys(n for span in clause.spans for n in ocr_notes_of.get(span, ()))
        )
        ocr_readings = [r for span in clause.spans for r in ocr_readings_of.get(span, ())]

        def record(
            step: str, input: dict[str, Any], output: dict[str, Any], status: Status = Status.ok
        ) -> None:
            append_trace(
                deps.store,
                TraceRecord(
                    run_id=run_id,
                    document_id=document_id,
                    clause_id=clause.clause_id,
                    step=step,
                    status=status,
                    input=input,
                    output=output,
                    created_at=datetime.now(UTC),
                    text_sha256=text_sha256,
                ),
                runs,
            )

        stated = clause.model_dump(mode="json")
        source: dict[str, Any] = {
            "content_hash": parsed.document.content_hash,
            "variant": deps.variant.value,
            "clauses": len(clauses),
        }
        if ocr_notes:
            source["notes"] = list(ocr_notes)
        record("extract", source, stated, clause.status)
        if ocr_readings:
            record(
                "ocr_check",
                {"content_hash": parsed.document.content_hash},
                {"readings": [reading.model_dump(mode="json") for reading in ocr_readings]},
                Status.needs_review if ocr_notes else Status.ok,
            )
        if clause.status is not Status.ok:
            quotes = tuple(
                (span, parsed.text[span.start : span.end])
                for conflict in clause.conflicts
                for _, span in conflict.pairs
            )
            return ClauseReading(
                clause=clause,
                status=clause.status,
                conflict_quotes=quotes,
                notes=(*shared_notes, *ocr_notes),
            )

        def needs_review(
            step: str, input: dict[str, Any], error: ValueError, notes: tuple[str, ...]
        ) -> ClauseReading:
            reason = _reason(error)
            record(step, input, {"error": reason}, Status.needs_review)
            return ClauseReading(
                clause=clause, status=Status.needs_review, notes=(*notes, f"Not scored: {reason}")
            )

        score_input = {"clause": stated, "rules_version": _RULES.version}
        try:
            result = score_clause(clause, _RULES)
        except RuleError as error:
            return needs_review("score", score_input, error, shared_notes)
        scored = result.model_dump(mode="json")
        record("score", score_input, scored)

        payout, paid = None, None
        notes = shared_notes
        if deal is None:
            notes += (_NO_DEAL,)
        elif len(clauses) > 1:
            notes += (_AMBIGUOUS_DEAL,)
        elif clause.liquidation_terms().seniority not in (None, StatedSeniority.senior_to_common):
            notes += (_OTHER_PREFERRED,)
        else:
            deal_input = {name: str(value) for name, value in deal._asdict().items()}
            payout_input = {"clause": stated, **deal_input}
            try:
                payout = simulate_payout(clause, *deal)
            except ValueError as error:
                notes += (f"Payout refused: {_reason(error)}",)
                record("payout", payout_input, {"error": _reason(error)}, Status.needs_review)
            else:
                paid = payout.model_dump(mode="json")
                record("payout", payout_input, paid)

        sheet_input = {"clause": stated, "rule_result": scored, "payout": paid}
        try:
            sheet = build_fact_sheet(clause, result, payout)
        except ValueError as error:
            return needs_review("fact_sheet", sheet_input, error, notes)
        facts = sheet.model_dump(mode="json")
        record("fact_sheet", sheet_input, facts)
        composed = _compose(sheet, parsed.text, compose, deps.check_policy)
        paragraph = composed.paragraph
        if composed.withheld_reason is not None:
            notes += (f"Paragraph withheld: {composed.withheld_reason}",)
        record(
            "compose",
            facts,
            {
                "paragraph": paragraph.model_dump(mode="json") if paragraph else None,
                "error": composed.trace_error,
            },
            Status.ok if paragraph else Status.needs_review,
        )
        return ClauseReading(
            clause=clause, status=clause.status, sheet=sheet, paragraph=paragraph, notes=notes
        )

    return tuple(map(read_clause, clauses))
