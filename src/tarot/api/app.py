"""A thin HTTP layer: it validates an upload and calls the ingest tool and the slice."""

import logging
import sqlite3
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from functools import cache, partial
from pathlib import Path, PurePosixPath
from threading import Lock
from typing import Annotated
from urllib.parse import urlsplit
from uuid import uuid4

import anyio
from fastapi import Depends, FastAPI, HTTPException, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from mcp.client.client import Client
from mcp.types import TextContent
from pydantic import ValidationError
from qdrant_client.http.exceptions import ApiException
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tarot import traces
from tarot.api.models import (
    DealState,
    PayoutContext,
    PayoutRequest,
    PayoutResponse,
    Problem,
    RunState,
    StepDone,
    UploadAccepted,
    UploadResult,
)
from tarot.api.payout import build_payout_context, compute_payout
from tarot.ingest.parse import Store
from tarot.llm import LlmClient, LlmError
from tarot.mcp_server.server import (
    POLICY_DOWN_REFUSAL,
    DealResult,
    Deps,
    IngestResult,
    build_server,
    default_deps,
)
from tarot.retention import DOCUMENT_SUFFIXES, discard_upload, has_upload_record
from tarot.schemas import RunId, TraceRecord, sha256_hex
from tarot.slice.run import ClauseReading, run_slice

MAX_UPLOAD_BYTES = 20_000_000
# the multipart boundaries and headers around the file
_FORM_BYTES = 16_384
_LOCAL_HOSTS = ["127.0.0.1", "localhost"]
_NOT_PROCESSED = "The upload could not be processed. The server log has the reason"
_GONE = "The document was deleted or has expired, so its result is no longer shown"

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


async def _call_ingest(deps: Deps, path: Path, run_id: str) -> IngestResult:
    async with Client(build_server(lambda: deps)) as client:
        arguments = {"path": str(path), "run_id": run_id}
        result = await client.call_tool("ingest_document", arguments)
    if not result.is_error:
        return IngestResult.model_validate(result.structured_content)
    text = "".join(c.text for c in result.content if isinstance(c, TextContent))
    reason = text.removeprefix("Error executing tool ingest_document").removeprefix(": ")
    # the tool names the stored file or its path, and the user knows neither
    reason = reason.replace(str(path), "The file").replace(path.name, "The file")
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


def _read_upload(deps: Deps, content: bytes, path: Path, run_id: str) -> UploadResult:
    deps.upload_dir.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    try:
        ingested = anyio.run(_call_ingest, deps, path, run_id)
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
    if ingested.status == "ok":
        client = deps.llm or LlmClient()
        readings = run_slice(ingested.document_id, run_id, deps, client, runs=deps.runs)
    return UploadResult(
        status=ingested.status,
        document_id=ingested.document_id,
        policy=ingested.policy,
        readings=readings,
    )


async def _raw_body(request: Request) -> bytes:
    return await request.body()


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
        records: list[TraceRecord] | None = None
        if job.runs is not None:
            try:
                records = traces.read(run_id, job.runs)
            except FileNotFoundError:
                records = []
            except ValueError:
                # a line that is still being written: keep the steps of the last read
                records = None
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
        result = future.result()
        # no sqlite here: a deletion removes the run's trace and the file, and polls must not wait
        # behind another upload. A quarantined upload has no quotes, and its file has moved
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

    return app


app = create_app()
