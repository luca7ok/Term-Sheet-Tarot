"""A thin HTTP layer: it validates requests and calls the MCP tools and the slice."""

import json
import logging
import re
import sqlite3
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from functools import cache, partial
from pathlib import Path, PurePosixPath
from threading import Lock
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import anyio
from fastapi import Depends, FastAPI, HTTPException, Request, UploadFile
from fastapi import Path as ApiPath
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, Response
from mcp.client.client import Client
from mcp.types import CallToolResult, TextContent
from pydantic import TypeAdapter, ValidationError
from qdrant_client.http.exceptions import ApiException
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tarot import traces
from tarot.api.models import (
    ConfirmRequest,
    ConfirmResponse,
    DealReview,
    DealState,
    OcrDoubt,
    PayoutContext,
    PayoutRequest,
    PayoutResponse,
    Problem,
    RunState,
    StepDone,
    UploadAccepted,
    UploadResult,
    ValidationProblem,
)
from tarot.api.payout import build_payout_context, compute_payout
from tarot.ingest.parse import PAGE_IMAGE_FOLDER, Store
from tarot.llm import LlmClient, LlmError
from tarot.mcp_server.server import (
    POLICY_DOWN_REFUSAL,
    ConfirmResult,
    DealResult,
    Deps,
    IngestResult,
    build_server,
    default_deps,
)
from tarot.policy import Policy, PolicyResult, PolicyServiceError
from tarot.retention import DOCUMENT_SUFFIXES, discard_upload, has_upload_record
from tarot.schemas import RunId, Status, TarotModel, TraceRecord, sha256_hex
from tarot.schemas.deal import DealTermName, DealTerms
from tarot.schemas.extraction import ExtractedClause, attributes_to_review
from tarot.schemas.ocr import Comparison, OcrReading
from tarot.slice.confirm import Choice, ChoiceRejected, contradictions, settle
from tarot.slice.deal import Choice as DealChoice
from tarot.slice.deal import DealRejected, supply, typed_value
from tarot.slice.explain import build_fact_sheet, render_template
from tarot.slice.run import UNNAMED_TERMS, ClauseReading, run_slice
from tarot.slice.verify import verify_paragraph

_OUTPUT_POLICIES = (Policy.legal_advice, Policy.alarmism)

MAX_UPLOAD_BYTES = 20_000_000
# the multipart boundaries and headers around the file
_FORM_BYTES = 16_384
_LOCAL_HOSTS = ["127.0.0.1", "localhost"]
_NOT_PROCESSED = "The upload could not be processed. The server log has the reason"
_GONE = "The document was deleted or has expired, so its result is no longer shown"
_NOT_READY = "The run has not finished with a readable document yet"
_BUSY = "The run is being written at this moment. Try again"
_NO_IMAGE = "The page image is not available"
_CHOICE: TypeAdapter[Choice] = TypeAdapter(Choice)

log = logging.getLogger(__name__)


class _Refused(Exception):
    """The message is written for the user and names no server path."""


def _too_large(max_bytes: int) -> str:
    return f"The file is larger than the limit of {max_bytes} bytes"


class _Guard:
    """Refuses requests from other sites, and cuts an oversized body off while it arrives."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # there are no accounts, so any page the user visits could otherwise post to this API
        origin = Headers(scope=scope).get("origin")
        if origin is not None and urlsplit(origin).hostname not in _LOCAL_HOSTS:
            refusal = JSONResponse({"detail": "Requests from other sites are refused"}, 403)
            await refusal(scope, receive, send)
            return
        received = 0

        async def limited() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.max_bytes + _FORM_BYTES:
                raise HTTPException(413, _too_large(self.max_bytes))
            return message

        await self.app(scope, limited, send)


def _unwrap_tool[T: TarotModel](
    name: str, result: CallToolResult, model: type[T], *, hide_path: Path | None = None
) -> T:
    if not result.is_error:
        return model.model_validate(result.structured_content)
    text = "".join(c.text for c in result.content if isinstance(c, TextContent))
    reason = text.removeprefix(f"Error executing tool {name}").removeprefix(": ")
    if hide_path is not None:
        # the tool names the stored file or its path, and the user knows neither
        reason = reason.replace(str(hide_path), "The file").replace(hide_path.name, "The file")
    raise _Refused(reason or _NOT_PROCESSED)


async def _call_extract_deal(deps: Deps, document_id: str, run_id: str) -> DealResult:
    async with Client(build_server(lambda: deps)) as client:
        arguments = {"document_id": document_id, "run_id": run_id}
        result = await client.call_tool("extract_deal_terms", arguments)
    if not result.is_error:
        return DealResult.model_validate(result.structured_content)
    text = "".join(c.text for c in result.content if isinstance(c, TextContent))
    reason = text.removeprefix("Error executing tool extract_deal_terms").removeprefix(": ")
    raise _Refused(reason or _NOT_PROCESSED)


async def _call_tool[T: TarotModel](
    deps: Deps,
    name: str,
    arguments: dict[str, object],
    model: type[T],
    *,
    hide_path: Path | None = None,
) -> T:
    # exit the MCP client before raising, so anyio does not wrap _Refused in an ExceptionGroup
    async with Client(build_server(lambda: deps)) as client:
        result = await client.call_tool(name, arguments)
    return _unwrap_tool(name, result, model, hide_path=hide_path)


def _message(error: BaseException) -> str:
    match error:
        case _Refused():
            return str(error)
        case LlmError():
            return "The model service is unavailable, so the term sheet was not read"
        case ApiException():
            return "The search index is unavailable"
        case sqlite3.Error():
            return "The database is unavailable"
        case _:
            return _NOT_PROCESSED


class _Job:
    def __init__(self) -> None:
        self.runs: Path | None = None
        self.upload: Path | None = None
        self.database: Path | None = None
        self.steps: tuple[StepDone, ...] = ()
        self.error: str | None = None
        self.future: Future[UploadResult] | None = None
        self.deal: Future[DealResult] | None = None
        self.latest_result: UploadResult | None = None


def _finish(run_id: str, job: _Job, future: Future[UploadResult]) -> None:
    if (error := future.exception()) is not None:
        # types only for the rest: their text can quote the document
        detail = str(error) if isinstance(error, _Refused | LlmError) else type(error).__name__
        log.error("run %s failed: %s (cause: %r)", run_id, detail, type(error.__cause__))
        job.error = _message(error)
        job.future = None


def _log_deal_failure(run_id: str, future: Future[DealResult]) -> None:
    if (error := future.exception()) is not None:
        # types only for the rest: their text can quote the document
        detail = str(error) if isinstance(error, _Refused | LlmError) else type(error).__name__
        log.error("the deal numbers of run %s were not read: %s", run_id, detail)


def _deal_state(run_id: str, future: Future[DealResult]) -> DealState:
    if not future.done():
        return DealState(run_id=run_id, state="running")
    if (error := future.exception()) is not None:
        return DealState(run_id=run_id, state="failed", error=_message(error))
    return DealState(run_id=run_id, state="done")


def _page_image_path(deps: Deps, document_id: str, page_number: int) -> Path | None:
    try:
        parsed = deps.store.get(document_id)
    except ValidationError:
        return None
    if parsed is None:
        return None
    page = next((p for p in parsed.document.pages if p.number == page_number), None)
    if page is None or page.image is None:
        return None
    folder = (deps.upload_dir / PAGE_IMAGE_FOLDER).resolve()
    path = (folder / page.image).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        return None
    return path


def _read_page_image(deps: Deps, document_id: str, page_number: int) -> bytes | None:
    path = _page_image_path(deps, document_id, page_number)
    if path is None:
        return None
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _ocr_doubts(
    deps: Deps,
    run_id: str,
    document_id: str,
    records: list[TraceRecord],
    *,
    scope: Literal["clause", "deal"],
    unresolved: dict[str, set[str]] | None = None,
    unresolved_deal: set[DealTermName] | None = None,
) -> tuple[OcrDoubt, ...]:
    items: list[tuple[str | None, object]] = []
    if scope == "clause":
        newest: dict[str, TraceRecord] = {}
        for record in records:
            if record.step == "ocr_check" and record.clause_id is not None:
                newest[record.clause_id] = record
        for clause_id, record in newest.items():
            raw = record.output.get("readings")
            if isinstance(raw, list):
                items.extend((clause_id, entry) for entry in raw)
    else:
        extracted = [r for r in records if r.step == "extract_deal_terms"]
        if extracted:
            raw = extracted[-1].input.get("ocr_readings")
            if isinstance(raw, list):
                items.extend((None, entry) for entry in raw)
    doubts: list[OcrDoubt] = []
    for item_clause_id, entry in items:
        reading = OcrReading.model_validate(entry)
        if reading.comparison is Comparison.agree:
            continue
        if (
            scope == "clause"
            and unresolved is not None
            and item_clause_id is not None
            and reading.attribute not in unresolved.get(item_clause_id, set())
        ):
            continue
        if (
            scope == "deal"
            and unresolved_deal is not None
            and reading.attribute not in {name.value for name in unresolved_deal}
        ):
            continue
        has_image = _page_image_path(deps, document_id, reading.page) is not None
        doubts.append(
            OcrDoubt(
                scope=scope,
                clause_id=item_clause_id,
                attribute=reading.attribute,
                page=reading.page,
                first=reading.first,
                second=reading.second,
                comparison=reading.comparison,
                reason=reading.reason,
                candidates=reading.candidates,
                image_url=f"/api/runs/{run_id}/pages/{reading.page}" if has_image else None,
            )
        )
    return tuple(doubts)


def _newest_extraction(records: list[TraceRecord]) -> dict[str, TraceRecord]:
    newest: dict[str, TraceRecord] = {}
    for record in records:
        if record.step == "extract" and record.clause_id is not None:
            if record.clause_id in newest:
                newest = {}
            newest[record.clause_id] = record
    return newest


def _prior_deal(
    records: list[TraceRecord],
) -> tuple[DealTerms | None, list[DealChoice], DealTerms | None]:
    extracted: DealTerms | None = None
    latest: DealTerms | None = None
    choices: list[DealChoice] = []
    for record in records:
        if record.step == "extract_deal_terms":
            deal_result = DealResult.model_validate(record.output)
            extracted = deal_result.deal
            latest = deal_result.deal
            choices = []
        elif record.step == "supply_deal_term" and extracted is not None:
            name = DealTermName(str(record.input["name"]))
            value = str(record.input["value"])
            currency = record.input["currency"]
            typed = typed_value(extracted, name, value, str(currency) if currency else None)
            choices.append((name, typed))
            latest = DealResult.model_validate(record.output).deal
    return extracted, choices, latest


def _unresolved_map(readings: tuple[ClauseReading, ...]) -> dict[str, set[str]]:
    return {
        reading.clause.clause_id: attributes_to_review(reading.clause)
        | {conflict.attribute for conflict in reading.clause.conflicts}
        for reading in readings
    }


def _read_upload(deps: Deps, content: bytes, path: Path, run_id: str) -> UploadResult:
    deps.upload_dir.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    try:
        ingested = anyio.run(
            lambda: _call_tool(
                deps,
                "ingest_document",
                {"path": str(path), "run_id": run_id},
                IngestResult,
                hide_path=path,
            )
        )
    except _Refused as refusal:
        # this refusal promises that nothing was stored
        if str(refusal) == POLICY_DOWN_REFUSAL:
            discard_upload(deps.store, path.name)
        raise
    finally:
        # a file with an upload record is left for retention to delete
        if not has_upload_record(deps.store, path.name):
            path.unlink(missing_ok=True)
    readings: tuple[ClauseReading, ...] = ()
    ocr_doubts: tuple[OcrDoubt, ...] = ()
    if ingested.status == "ok":
        client = deps.llm or LlmClient()
        readings = run_slice(ingested.document_id, run_id, deps, client, runs=deps.runs)
        records = traces.read(run_id, deps.runs)
        ocr_doubts = _ocr_doubts(
            deps,
            run_id,
            ingested.document_id,
            records,
            scope="clause",
            unresolved=_unresolved_map(readings),
        )
    return UploadResult(
        status=ingested.status,
        document_id=ingested.document_id,
        policy=ingested.policy,
        readings=readings,
        ocr_doubts=ocr_doubts,
    )


async def _raw_body(request: Request) -> bytes:
    return await request.body()


def _validate_confirm(
    records: list[TraceRecord],
    document_text: str,
    payload: ConfirmRequest,
) -> dict[str, str]:
    errors: dict[str, str] = {}
    extractions = _newest_extraction(records)
    extracted_clauses = {
        cid: ExtractedClause.model_validate_json(json.dumps(rec.output))
        for cid, rec in extractions.items()
    }
    by_clause: dict[str, list[tuple[str, object]]] = {}
    for item in payload.clauses:
        by_clause.setdefault(item.clause_id, []).append((item.attribute, item.value))
    for clause_id, items in by_clause.items():
        extraction = extractions.get(clause_id)
        if extraction is None:
            for attr, _ in items:
                errors[f"clause:{clause_id}:{attr}"] = "Unknown clause"
            continue
        original = extracted_clauses[clause_id]
        after = records[records.index(extraction) + 1 :]
        prior = [
            _CHOICE.validate_python((r.input["attribute"], r.input["value"]))
            for r in after
            if r.step == "confirm_value" and r.clause_id == clause_id
        ]
        others = [
            clause
            for cid, clause in extracted_clauses.items()
            if cid != clause_id and clause.clause_type is original.clause_type
        ]
        accepted: list[Choice] = []
        for attr, value in items:
            key = f"clause:{clause_id}:{attr}"
            try:
                choice = _CHOICE.validate_python((attr, value))
                settle(original, [*prior, *accepted, choice], document_text, others)
            except ValidationError:
                errors[key] = f"{attr}: the value is not valid"
            except ChoiceRejected as error:
                errors[key] = str(error)
            else:
                accepted.append(choice)
    if payload.deal_terms:
        extracted_deal, prior_deal_choices, _ = _prior_deal(records)
        if extracted_deal is None:
            for deal_item in payload.deal_terms:
                errors[f"deal:{deal_item.name}"] = "Deal terms have not been extracted yet"
        else:
            accepted_deal = list(prior_deal_choices)
            for deal_item in payload.deal_terms:
                key = f"deal:{deal_item.name}"
                try:
                    typed = typed_value(
                        extracted_deal, deal_item.name, deal_item.value, deal_item.currency
                    )
                    supply(extracted_deal, [*accepted_deal, (deal_item.name, typed)])
                except DealRejected as error:
                    errors[key] = str(error)
                else:
                    accepted_deal.append((deal_item.name, typed))
    return errors


def _chosen_by_user(clause: ExtractedClause) -> set[str]:
    return {*clause.user_supplied, *clause.user_confirmed, *clause.user_left_out}


def _attributes_named(clause: ExtractedClause, note: str) -> set[str]:
    # only before the first quote mark: the rest can be text from the document
    words = re.findall(r"\w+", note.partition('"')[0])
    return type(clause.attributes).model_fields.keys() & set(words)


def _cross_clause_notes(
    reading: ClauseReading, readings: tuple[ClauseReading, ...]
) -> tuple[str, ...]:
    """The notes that depend on the other clauses, so a choice for one can change them for all."""
    clauses = [other.clause for other in readings]
    unnamed = len(clauses) > 1 and any(clause.series is None for clause in clauses)
    others = [clause for clause in clauses if clause.clause_id != reading.clause.clause_id]
    warnings = contradictions(reading.clause, others) if _chosen_by_user(reading.clause) else ()
    return (*((UNNAMED_TERMS,) if unnamed else ()), *warnings)


def _readings_after(
    before: tuple[ClauseReading, ...],
    records: list[TraceRecord],
    saved: set[str],
    document_text: str,
    check_policy: Callable[[str, Policy], PolicyResult],
) -> tuple[ClauseReading, ...]:
    extractions = _newest_extraction(records)
    confirmed = {
        record.clause_id: ConfirmResult.model_validate_json(json.dumps(record.output))
        for record in records
        if record.step == "confirm_value" and record.clause_id in saved
    }
    readings: list[ClauseReading] = []
    for reading in before:
        clause_id = reading.clause.clause_id
        if clause_id in confirmed:
            ocr_notes = extractions[clause_id].input.get("notes")
            updated = _updated_reading(
                confirmed[clause_id],
                tuple(map(str, ocr_notes)) if isinstance(ocr_notes, list) else (),
                document_text,
                check_policy,
            )
        else:
            stale = _cross_clause_notes(reading, before)
            own = tuple(note for note in reading.notes if note not in stale)
            updated = reading.model_copy(update={"notes": own})
        readings.append(updated)
    after = tuple(readings)
    return tuple(
        reading.model_copy(update={"notes": (*_cross_clause_notes(reading, after), *reading.notes)})
        for reading in after
    )


def _updated_reading(
    confirm: ConfirmResult,
    ocr_notes: tuple[str, ...],
    document_text: str,
    check_policy: Callable[[str, Policy], PolicyResult],
) -> ClauseReading:
    reason = confirm.reason
    for note in ocr_notes:
        # the tool joins the notes into its reason, and here each one stays a note of its own
        reason = reason.replace(f"; {note}", "") if reason else None
    chosen = _chosen_by_user(confirm.clause)
    notes = [
        *([reason] if reason else []),
        *(
            n
            for n in ocr_notes
            if not (named := _attributes_named(confirm.clause, n)) or named - chosen
        ),
    ]
    status = confirm.status
    sheet = None
    paragraph = None
    if confirm.result is not None:
        try:
            sheet = build_fact_sheet(confirm.clause, confirm.result, None)
        except ValueError as error:
            status = Status.needs_review
            notes.append(f"Not scored: {error}")
        else:

            @cache
            def one_verdict(text: str) -> str | None:
                for policy in _OUTPUT_POLICIES:
                    checked = check_policy(text, policy)
                    if checked.flagged:
                        return f"{policy} score {checked.score}, threshold {checked.threshold}"
                return None

            template = render_template(sheet)
            try:
                report = verify_paragraph(template, sheet, document_text, one_verdict)
            except PolicyServiceError:
                notes.append("Paragraph withheld: policy check unavailable")
            else:
                if report.passed:
                    paragraph = template
                else:
                    check = report.failures[0].check
                    notes.append(f"Paragraph withheld: the template failed the {check} check")
    conflict_quotes = tuple(
        (span, document_text[span.start : span.end])
        for conflict in confirm.clause.conflicts
        for _, span in conflict.pairs
    )
    return ClauseReading(
        clause=confirm.clause,
        status=status,
        conflict_quotes=conflict_quotes,
        sheet=sheet,
        paragraph=paragraph,
        notes=tuple(notes),
    )


async def _apply_confirm(
    deps: Deps, run_id: str, document_id: str, payload: ConfirmRequest
) -> None:
    handles = {"document_id": document_id, "run_id": run_id}
    for item in payload.clauses:
        await _call_tool(
            deps, "confirm_value", handles | item.model_dump(mode="json"), ConfirmResult
        )
    for deal_item in payload.deal_terms:
        await _call_tool(
            deps, "supply_deal_term", handles | deal_item.model_dump(mode="json"), DealResult
        )


def _what_was_saved(
    payload: ConfirmRequest, written: list[TraceRecord], readings: tuple[ClauseReading, ...]
) -> str:
    clauses = {reading.clause.clause_id: reading.clause for reading in readings}

    def label(attribute: str, clause_id: str) -> str:
        clause = clauses[clause_id]
        series = clause.series or "series not stated"
        return f"{attribute} ({clause.clause_type}, {series})".replace("_", " ")

    saved_clauses = {(r.clause_id, r.input["attribute"]) for r in written if r.clause_id}
    saved_deal = {r.input["name"] for r in written if r.step == "supply_deal_term"}
    saved: list[str] = []
    lost: list[str] = []
    for item in payload.clauses:
        kept = (item.clause_id, item.attribute) in saved_clauses
        (saved if kept else lost).append(label(item.attribute, item.clause_id))
    for deal_item in payload.deal_terms:
        (saved if deal_item.name in saved_deal else lost).append(deal_item.name.replace("_", " "))
    return f"Saved: {', '.join(saved) or 'nothing'}. Not saved: {', '.join(lost) or 'nothing'}."


def _confirm_work(
    deps: Deps,
    run_id: str,
    job: _Job,
    initial_result: UploadResult,
    payload: ConfirmRequest,
) -> ConfirmResponse | dict[str, str]:
    base_result = job.latest_result if job.latest_result is not None else initial_result
    parsed = deps.store.get(base_result.document_id)
    if parsed is None:
        raise _Refused(_GONE)
    records = traces.read(run_id, deps.runs)
    field_errors = _validate_confirm(records, parsed.text, payload)
    if field_errors:
        return field_errors
    failure: _Refused | None = None
    try:
        anyio.run(lambda: _apply_confirm(deps, run_id, base_result.document_id, payload))
    except _Refused as refusal:
        failure = refusal
    # the trace says what was stored, also when a later write failed
    after_records = traces.read(run_id, deps.runs)
    written = after_records[len(records) :]
    saved = {r.clause_id for r in written if r.step == "confirm_value" and r.clause_id}
    readings = _readings_after(
        base_result.readings, after_records, saved, parsed.text, deps.check_policy
    )
    _, _, latest_deal = _prior_deal(after_records)
    warnings = tuple(
        dict.fromkeys(
            note
            for reading in readings
            for note in _cross_clause_notes(reading, readings)
            if note != UNNAMED_TERMS
        )
    )
    ocr_doubts = _ocr_doubts(
        deps,
        run_id,
        base_result.document_id,
        after_records,
        scope="clause",
        unresolved=_unresolved_map(readings),
    )
    deal_doubts = _ocr_doubts(
        deps,
        run_id,
        base_result.document_id,
        after_records,
        scope="deal",
        unresolved_deal=set(latest_deal.missing) if latest_deal is not None else set(),
    )
    updated_result = base_result.model_copy(update={"readings": readings, "ocr_doubts": ocr_doubts})
    job.latest_result = updated_result
    if failure is not None:
        reason = str(failure)
        if reason == _NOT_PROCESSED:
            reason = "The answers could not all be saved. The server log has the reason"
        raise _Refused(f"{reason}. {_what_was_saved(payload, written, readings)}") from failure
    return ConfirmResponse(
        result=updated_result, deal=latest_deal, deal_doubts=deal_doubts, warnings=warnings
    )


def _deal_terms_work(deps: Deps, run_id: str, document_id: str) -> DealReview:
    records = traces.read(run_id, deps.runs)
    _, _, existing = _prior_deal(records)
    if existing is None:
        deal_result = anyio.run(
            lambda: _call_tool(
                deps,
                "extract_deal_terms",
                {"document_id": document_id, "run_id": run_id},
                DealResult,
            )
        )
        deal = deal_result.deal
        records = traces.read(run_id, deps.runs)
    else:
        deal = existing
    doubts = _ocr_doubts(
        deps,
        run_id,
        document_id,
        records,
        scope="deal",
        unresolved_deal=set(deal.missing),
    )
    return DealReview(deal=deal, ocr_doubts=doubts)


def create_app(
    deps_factory: Callable[[], Deps] = default_deps, *, max_bytes: int = MAX_UPLOAD_BYTES
) -> FastAPI:
    app = FastAPI(title="Term Sheet Tarot")
    app.add_middleware(_Guard, max_bytes=max_bytes)
    # against DNS rebinding, which would let another site read the answers
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=_LOCAL_HOSTS)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: object, exc: RequestValidationError) -> JSONResponse:
        # the input can be bytes or NaN, which JSON cannot hold, and it must not be echoed
        errors = [{k: v for k, v in error.items() if k != "input"} for error in exc.errors()]
        errors = jsonable_encoder(errors, custom_encoder={float: lambda v: str(v)})
        return JSONResponse({"detail": errors}, status_code=422)

    deps = cache(deps_factory)
    # one thread, because sqlite stays on the thread that opened it
    worker = ThreadPoolExecutor(max_workers=1)
    # shortcut: jobs live in memory until restart, drop old ones when a server runs for long
    jobs: dict[str, _Job] = {}
    deal_lock = Lock()

    def _live_run(run_id: RunId) -> tuple[_Job, list[TraceRecord], UploadResult]:
        job = jobs.get(run_id)
        if job is None:
            raise HTTPException(404, "Unknown run. The server may have restarted: upload again")
        future = job.future
        if future is None or not future.done() or future.exception() is not None:
            raise HTTPException(409, _NOT_READY)
        records = _read_trace(job, run_id)
        result = job.latest_result if job.latest_result is not None else future.result()
        has_file = result.status != "ok" or (job.upload is not None and job.upload.is_file())
        if records == [] or not has_file:
            jobs.pop(run_id, None)
            raise HTTPException(404, _GONE)
        if records is None:
            raise HTTPException(503, _BUSY)
        if result.status != "ok":
            raise HTTPException(409, _NOT_READY)
        return job, records, result

    def _read_trace(job: _Job, run_id: RunId) -> list[TraceRecord] | None:
        if job.runs is None:
            return []
        try:
            return traces.read(run_id, job.runs)
        except FileNotFoundError:
            return []
        except ValueError:
            # a line that is still being written: keep the steps of the last read
            return None

    def work(job: _Job, content: bytes, suffix: str, run_id: str) -> UploadResult:
        try:
            d = deps()
        except (ImportError, OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            raise _Refused(
                "The server could not start: a required service or file is not available"
            ) from error
        job.runs = d.runs
        job.database = Path(d.store.db.execute("PRAGMA database_list").fetchone()[2])
        job.upload = d.upload_dir / f"{uuid4().hex}{suffix}"
        return _read_upload(d, content, job.upload, run_id)

    @app.post(
        "/api/uploads",
        status_code=202,
        responses={code: {"model": Problem} for code in (400, 403, 413, 415)},
    )
    def upload(file: UploadFile) -> UploadAccepted:
        suffix = PurePosixPath(file.filename or "").suffix.lower()
        if suffix not in DOCUMENT_SUFFIXES:
            accepted = ", ".join(sorted(DOCUMENT_SUFFIXES))
            raise HTTPException(415, f"This file type is not accepted. Use one of: {accepted}")
        content = file.file.read(max_bytes + 1)
        if not content:
            raise HTTPException(400, "The file is empty")
        if len(content) > max_bytes:
            raise HTTPException(413, _too_large(max_bytes))
        run_id = uuid4().hex
        job = _Job()
        future = worker.submit(work, job, content, suffix, run_id)
        job.future = future
        jobs[run_id] = job
        future.add_done_callback(partial(_finish, run_id, job))
        return UploadAccepted(run_id=run_id)

    @app.get("/api/runs/{run_id}", responses={404: {"model": Problem}})
    def run_state(run_id: RunId) -> RunState:
        job = jobs.get(run_id)
        if job is None:
            raise HTTPException(404, "Unknown run. The server may have restarted: upload again")
        # read before the trace, so that a finished run never shows fewer steps than it ran
        future = job.future
        done = future is None or future.done()
        records = _read_trace(job, run_id)
        if records is not None:
            job.steps = tuple(
                StepDone(step=r.step, clause_id=r.clause_id, status=r.status) for r in records
            )
        if not done:
            return RunState(run_id=run_id, state="running", steps=job.steps)
        if future is None:
            return RunState(run_id=run_id, state="failed", steps=job.steps, error=job.error)
        if (error := future.exception()) is not None:
            message = _message(error)
            job.error = message
            job.future = None
            return RunState(run_id=run_id, state="failed", steps=job.steps, error=message)
        result = job.latest_result if job.latest_result is not None else future.result()
        # no sqlite here: it stays on the worker, which can be busy with another upload
        has_file = result.status != "ok" or (job.upload is not None and job.upload.is_file())
        if records == [] or not has_file:
            jobs.pop(run_id, None)
            raise HTTPException(404, _GONE)
        return RunState(run_id=run_id, state="done", steps=job.steps, result=result)

    def finished_job(run_id: RunId) -> tuple[_Job, UploadResult, list[TraceRecord]]:
        job = jobs.get(run_id)
        if job is None:
            raise HTTPException(404, "Unknown run. The server may have restarted: upload again")
        future = job.future
        if future is None or not future.done() or future.exception() is not None:
            raise HTTPException(409, "The run has no finished reading")
        result = future.result()
        if result.status != "ok":
            raise HTTPException(409, "The upload was quarantined, so it has no deal numbers")
        records: list[TraceRecord] = []
        if job.runs is not None:
            try:
                records = traces.read(run_id, job.runs)
            except FileNotFoundError:
                records = []
            except ValueError as error:
                raise HTTPException(409, "The run trace could not be read") from error
        has_file = job.upload is not None and job.upload.is_file()
        if not records or not has_file:
            jobs.pop(run_id, None)
            raise HTTPException(404, _GONE)
        return job, result, records

    def open_document_text(job: _Job, document_id: str, records: list[TraceRecord]) -> str:
        if any(r.step == "extract" and r.text_sha256 is None for r in records):
            raise HTTPException(
                409, "The run does not record which document text it read: upload again"
            )
        assert job.database is not None
        try:
            # its own connection: the worker's belongs to that thread, which an upload can hold
            store = Store(job.database)
            with closing(store.db):
                parsed = store.get(document_id)
        except sqlite3.Error as error:
            raise HTTPException(502, _message(error)) from error
        if parsed is None:
            raise HTTPException(404, _GONE)
        digest = sha256_hex(parsed.text)
        if any(r.text_sha256 not in (None, digest) for r in records):
            raise HTTPException(
                409, "The document has changed since this run started: upload again"
            )
        return parsed.text

    @app.post(
        "/api/runs/{run_id}/deal",
        status_code=202,
        responses={code: {"model": Problem} for code in (404, 409)},
    )
    def extract_deal(run_id: RunId) -> DealState:
        job, result, _ = finished_job(run_id)

        def run_on_worker() -> DealResult:
            return anyio.run(_call_extract_deal, deps(), result.document_id, run_id)

        with deal_lock:
            future = job.deal
            if future is None or future.done():
                future = job.deal = worker.submit(run_on_worker)
                future.add_done_callback(partial(_log_deal_failure, run_id))
        return _deal_state(run_id, future)

    @app.get("/api/runs/{run_id}/deal", responses={404: {"model": Problem}})
    def deal_state(run_id: RunId) -> DealState:
        job = jobs.get(run_id)
        if job is None:
            raise HTTPException(404, "Unknown run. The server may have restarted: upload again")
        if job.deal is None:
            raise HTTPException(404, "The deal numbers of this run were not requested")
        return _deal_state(run_id, job.deal)

    @app.get(
        "/api/runs/{run_id}/payout",
        responses={code: {"model": Problem} for code in (404, 409, 502)},
    )
    def payout_context(run_id: RunId, clause_id: str) -> PayoutContext:
        job, result, records = finished_job(run_id)
        document_text = open_document_text(job, result.document_id, records)
        context = build_payout_context(run_id, clause_id, records, document_text)
        if context is None:
            raise HTTPException(404, "Unknown clause in this run")
        return context

    @app.post(
        "/api/runs/{run_id}/payout",
        responses={code: {"model": Problem} for code in (404, 409, 422, 502)},
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "required": ["clause_id", "exit_value"],
                            "additionalProperties": False,
                            "properties": {
                                "clause_id": {"type": "string", "minLength": 1, "pattern": r"\S"},
                                "exit_value": {
                                    "type": "string",
                                    "pattern": r"^[0-9]+(\.[0-9]{1,6})?$",
                                },
                            },
                        }
                    }
                },
            }
        },
    )
    def simulate_clause_payout(
        run_id: RunId, raw_body: Annotated[bytes, Depends(_raw_body)]
    ) -> PayoutResponse:
        job, result, records = finished_job(run_id)
        try:
            payload = PayoutRequest.model_validate_json(raw_body)
        except ValidationError as error:
            raise RequestValidationError(error.errors()) from error
        document_text = open_document_text(job, result.document_id, records)
        payout = compute_payout(
            run_id,
            payload.clause_id,
            payload.exit_value,
            records,
            document_text,
        )
        if payout is None:
            raise HTTPException(404, "Unknown clause in this run")
        return payout

    @app.get(
        "/api/runs/{run_id}/pages/{page_number}",
        responses={code: {"model": Problem} for code in (404, 409, 503)},
    )
    def page_image(run_id: RunId, page_number: int = ApiPath(ge=1)) -> Response:
        _, _, result = _live_run(run_id)
        data = worker.submit(
            lambda: _read_page_image(deps(), result.document_id, page_number)
        ).result()
        if data is None:
            raise HTTPException(404, _NO_IMAGE)
        return Response(
            content=data,
            media_type="image/png",
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
        )

    @app.post(
        "/api/runs/{run_id}/deal-terms",
        responses={code: {"model": Problem} for code in (404, 409, 503)},
    )
    def deal_terms(run_id: RunId) -> DealReview:
        _, _, result = _live_run(run_id)
        try:
            return worker.submit(
                lambda: _deal_terms_work(deps(), run_id, result.document_id)
            ).result()
        except _Refused as refusal:
            text = str(refusal)
            code = 503 if "unavailable" in text or "no language model" in text else 422
            raise HTTPException(code, text) from refusal

    @app.post(
        "/api/runs/{run_id}/confirm",
        response_model=ConfirmResponse,
        responses={
            404: {"model": Problem},
            409: {"model": Problem},
            422: {"model": ValidationProblem},
            503: {"model": Problem},
        },
    )
    def confirm(run_id: RunId, payload: ConfirmRequest) -> ConfirmResponse | JSONResponse:
        job, _, result = _live_run(run_id)
        try:
            outcome = worker.submit(
                lambda: _confirm_work(deps(), run_id, job, result, payload)
            ).result()
        except _Refused as refusal:
            text = str(refusal)
            code = 404 if text == _GONE else 409
            raise HTTPException(code, text) from refusal
        if isinstance(outcome, dict):
            return JSONResponse(
                ValidationProblem(
                    detail="Some values could not be saved",
                    field_errors=outcome,
                ).model_dump(mode="json"),
                status_code=422,
            )
        return outcome

    return app


app = create_app()
