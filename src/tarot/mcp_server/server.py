import json
import logging
import os
import re
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from functools import cache
from pathlib import Path
from typing import Literal, NamedTuple, get_args

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, JsonValue, TypeAdapter, ValidationError
from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import ApiException

from tarot import traces
from tarot.forecasting.market import (
    SOURCES,
    Forecaster,
    MarketDataError,
    forecast_market,
    timestral_forecaster,
)
from tarot.ingest.chunk import chunk, qwen_token_counter
from tarot.ingest.company import (
    MAX_FILE_BYTES,
    CompanyDataKind,
    CompanyDataRejected,
    MappingRejected,
    grid_text,
    parse_company_data,
    put_company_data,
    read_grid,
)
from tarot.ingest.company import (
    SUFFIXES as SHEET_SUFFIXES,
)
from tarot.ingest.index import Embedder, index_chunks, qwen_embedder
from tarot.ingest.ocr import OcrReader, read_page, review_ocr_numbers
from tarot.ingest.parse import (
    PAGE_IMAGE_FOLDER,
    DocumentRejected,
    ParsedDocument,
    Store,
    load_or_parse,
)
from tarot.ingest.second_reader import (
    PageReading,
    compare_ocr_numbers,
    read_page_again,
    stored_page_reader,
)
from tarot.llm import LlmClient, LlmError
from tarot.ontology import CLAUSE_ADAPTER, Clause, ClauseType, expand, match_patterns
from tarot.policy import Policy, PolicyResult, PolicyServiceError, check_policy
from tarot.retention import (
    DOCUMENT_SUFFIXES,
    QUARANTINE_FOLDER,
    DeletionRefused,
    DeletionResult,
    Places,
    Upload,
    UploadDeleted,
    UploadKind,
    append_trace,
    confirm_stored,
    delete_company_data,
    delete_document,
    file_hash,
    quarantine_stem,
    record_upload,
    storing,
)
from tarot.retrieval.search import Hit, search
from tarot.schemas import (
    ChunkingVariant,
    DocumentSource,
    Status,
    TarotModel,
    TraceRecord,
    sha256_hex,
)
from tarot.schemas.company import KpiSeries
from tarot.schemas.deal import DealTermName, DealTerms
from tarot.schemas.extraction import (
    ATTRIBUTES,
    ClauseSpan,
    ExtractedClause,
    ExtractedType,
    StatedSeniority,
    attributes_to_review,
    to_gold,
)
from tarot.schemas.forecast import QuantileForecast
from tarot.schemas.instrument import Classification, InstrumentType
from tarot.schemas.ocr import OcrReading
from tarot.schemas.scoring import PayoutResult, RuleResult
from tarot.schemas.status import RowError
from tarot.simulation.payout import simulate_payout
from tarot.slice.classify import classify
from tarot.slice.confirm import Choice, ChoiceRejected, contradictions, settle
from tarot.slice.deal import Choice as DealChoice
from tarot.slice.deal import DealRejected, extract_deal, other_series, supply, typed_value
from tarot.slice.locate import extract_document
from tarot.slice.rules import RuleError, rules_for, score_clause

log = logging.getLogger(__name__)

POLICY_DOWN_REFUSAL = "Policy service unavailable: the upload was refused and nothing was stored"

_CHOICE: TypeAdapter[Choice] = TypeAdapter(Choice)
_OTHER_PREFERRED = "other preferred stock shares the exit, and its terms are not simulated"
_NOT_STATED = "not stated in the document"


@dataclass
class Deps:
    store: Store
    qdrant: QdrantClient
    embed: Embedder
    count_tokens: Callable[[str], int]
    variant: ChunkingVariant
    upload_dir: Path
    check_policy: Callable[[str, Policy], PolicyResult]
    runs: Path
    ocr: OcrReader | None = None
    second_ocr: OcrReader | None = None
    llm: LlmClient | None = None
    load_forecaster: Callable[[], Forecaster] | None = None
    market_data: Path = SOURCES


def _save_page_images(upload_dir: Path, parsed: ParsedDocument) -> None:
    folder = upload_dir / PAGE_IMAGE_FOLDER
    for page in parsed.document.pages:
        if page.image is not None:
            folder.mkdir(exist_ok=True)
            (folder / page.image).write_bytes(parsed.page_images[page.number])


def allows_cpu() -> bool:
    setting = os.environ.get("TAROT_EMBED_ALLOW_CPU", "0")
    if setting not in ("0", "1"):
        raise ValueError(f"TAROT_EMBED_ALLOW_CPU must be 0 or 1, not {setting!r}")
    return setting == "1"


def default_deps() -> Deps:
    return Deps(
        Store(Path(os.environ.get("TAROT_DB", "data/tarot.db"))),
        QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333")),
        qwen_embedder(allow_cpu=allows_cpu()),
        qwen_token_counter(),
        ChunkingVariant(os.environ.get("TAROT_VARIANT", "c2")),
        Path(os.environ.get("TAROT_UPLOAD_DIR", "data/uploads")),
        check_policy,
        traces.RUNS,
        read_page,
        read_page_again,
        LlmClient(),
        cache(timestral_forecaster),
        Path(os.environ.get("TAROT_MARKET_DATA", SOURCES)),
    )


class IngestResult(TarotModel):
    document_id: str
    chunks: int
    embedded: int
    skipped: int
    status: Literal["ok", "quarantined"]
    policy: PolicyResult
    already_stored: bool = Field(
        description="True if this ID already held exactly this content before the call"
    )


class SearchResult(TarotModel):
    document_id: str
    hits: list[Hit]


class PatternHit(TarotModel):
    id: str
    description: str
    reads: list[ClauseType]


class GraphResult(TarotModel):
    patterns: list[PatternHit]
    expansions: dict[ClauseType, list[ClauseType]]
    not_checked: list[str] = Field(
        description="IDs of clauses that no pattern was tested on, so their risk is unknown"
    )


class InstrumentResult(TarotModel):
    document_id: str
    run_id: str
    classification: Classification


class ClauseEntry(TarotModel):
    clause: ExtractedClause
    reason: str | None = Field(default=None, description="Why the clause is not ok")


class DroppedChoice(TarotModel):
    clause_id: str
    attribute: str
    value: JsonValue


class ClausesResult(TarotModel):
    document_id: str
    run_id: str
    clauses: tuple[ClauseEntry, ...] = Field(
        description="At least one entry for each clause type, also when the document lacks it"
    )
    dropped: tuple[DroppedChoice, ...] = Field(
        default=(),
        description="What the user had confirmed before this new extraction and no longer counts",
    )


class _ClauseResult(TarotModel):
    document_id: str
    run_id: str
    clause_id: str
    status: Status
    reason: str | None = Field(default=None, description="Why an extracted clause has no result")


class ScoreResult(_ClauseResult):
    result: RuleResult | None = None


class ConfirmResult(ScoreResult):
    clause: ExtractedClause
    warnings: tuple[str, ...] = Field(
        default=(), description="Values of this clause that contradict another clause of the run"
    )


class CompanyDataResult(TarotModel):
    company_id: str
    kind: CompanyDataKind
    status: Literal["ok", "rejected", "quarantined"]
    rows: int = 0
    too_short_to_forecast: bool | None = Field(
        default=None, description="Only for a stored KPI sheet: it has under 12 months"
    )
    errors: tuple[RowError, ...] = ()
    suggested_mapping: dict[str, str] = Field(
        default_factory=dict, description="Column name in the file to template name"
    )


class MarketForecastResult(TarotModel):
    status: Status
    reason: str | None = None
    forecast: QuantileForecast | None = None


class SuppliedDealValue(TarotModel):
    name: DealTermName
    value: str
    currency: str | None


class DealResult(TarotModel):
    document_id: str
    run_id: str
    deal: DealTerms
    dropped: tuple[SuppliedDealValue, ...] = Field(
        default=(),
        description="What the user had given before this new extraction and no longer counts",
    )


class PayoutToolResult(_ClauseResult):
    result: PayoutResult | None = None
    currency: str | None = Field(
        default=None, description="Of every amount. Null if the caller sent the deal numbers"
    )
    sources: dict[str, Literal["caller", "deal_terms"]] = Field(
        default_factory=dict, description="Where each number that went into the payout came from"
    )


class _OcrCheck(TarotModel):
    readings: tuple[OcrReading, ...]


@dataclass(frozen=True)
class _Run:
    records: list[TraceRecord]
    text_sha256: str
    text: str


def _read_run(
    d: Deps, document_id: str, run_id: str, *, may_start: bool = False
) -> list[TraceRecord]:
    try:
        records = traces.read(run_id, d.runs)
    except ValidationError as error:
        raise ToolError(f"{run_id!r} is not a valid run_id") from error
    except FileNotFoundError as error:
        if may_start:
            return []
        raise ToolError(f"unknown run_id {run_id!r}") from error
    except ValueError as error:
        # without the error text, which can quote the document
        log.error("the trace of run %s cannot be read", run_id)
        raise ToolError(f"the trace of run {run_id!r} cannot be read") from error
    if any(record.document_id != document_id for record in records):
        raise ToolError(f"run {run_id!r} does not belong to document {document_id!r}")
    return records


def _open_run(d: Deps, document_id: str, run_id: str) -> _Run:
    records = _read_run(d, document_id, run_id)
    if any(r.step == "extract" and r.text_sha256 is None for r in records):
        raise ToolError(
            f"run {run_id!r} does not record which document text it read: start a new run"
        )
    parsed = d.store.get(document_id)
    text_sha256 = sha256_hex(parsed.text) if parsed else None
    if (
        parsed is None
        or text_sha256 is None
        or any(r.text_sha256 not in (None, text_sha256) for r in records)
    ):
        raise ToolError(
            f"document {document_id!r} has changed since run {run_id!r} started: start a new run"
        )
    return _Run(records, text_sha256, parsed.text)


class _Extraction(NamedTuple):
    clauses: dict[str, TraceRecord]
    last: int


def _extractions(records: Sequence[TraceRecord]) -> list[_Extraction]:
    found: list[_Extraction] = []
    for index, record in enumerate(records):
        if record.step == "extract" and record.clause_id is not None:
            if not found or record.clause_id in found[-1].clauses:
                found.append(_Extraction({}, index))
            found[-1].clauses[record.clause_id] = record
            found[-1] = found[-1]._replace(last=index)
    return found


def _is_complete(extraction: _Extraction) -> bool:
    expected = [record.input.get("clauses") for record in extraction.clauses.values()][-1:]
    return expected == [len(extraction.clauses)]


def _newest_extraction(run: _Run) -> dict[str, TraceRecord]:
    newest = _extractions(run.records)[-1:]
    if not (newest and _is_complete(newest[0])):
        raise ToolError(
            f"run {run.records[0].run_id!r} has no complete extraction: extract the clauses again"
        )
    return newest[0].clauses


def _extracted_clause(run: _Run, clause_id: str) -> ExtractedClause:
    record = _newest_extraction(run).get(clause_id)
    if record is None:
        raise ToolError(f"unknown clause_id {clause_id!r} in run {run.records[0].run_id!r}")
    try:
        return ExtractedClause.model_validate_json(json.dumps(record.output))
    except ValidationError as error:
        needed = "valid" if "attributes" in record.output else "a valid liquidation preference"
        raise ToolError(f"clause {clause_id!r} in run {record.run_id!r} is not {needed}") from error


def _choices(run: _Run, clause_id: str) -> list[Choice]:
    extraction = _newest_extraction(run)[clause_id]
    after = run.records[run.records.index(extraction) + 1 :]
    try:
        return [
            _CHOICE.validate_python((record.input["attribute"], record.input["value"]))
            for record in after
            if record.step == "confirm_value" and record.clause_id == clause_id
        ]
    except (KeyError, ValidationError) as error:
        run_id = extraction.run_id
        raise ToolError(f"the choices for {clause_id!r} in run {run_id!r} are not valid") from error


def _comparable_ids(run: _Run, clause_id: str) -> list[str]:
    records = _newest_extraction(run)
    clause_type = records[clause_id].output.get("clause_type")
    return [
        other
        for other, record in records.items()
        if other != clause_id
        and record.output.get("clause_type") == clause_type
        and "attributes" in record.output
    ]


def _stored_clause(run: _Run, clause_id: str) -> ExtractedClause:
    clause = _extracted_clause(run, clause_id)
    choices = _choices(run, clause_id)
    if not choices:
        return clause
    others = [_extracted_clause(run, other) for other in _comparable_ids(run, clause_id)]
    try:
        return settle(clause, choices, run.text, others)
    except ChoiceRejected as error:
        raise ToolError(
            f"a stored choice for clause {clause_id!r} in run {run.records[0].run_id!r} is no "
            f"longer valid ({error}): extract the clauses again"
        ) from error


def _not_scored(run: _Run) -> str | None:
    classified = [record for record in run.records if record.step == "classify_instrument"]
    if not classified:
        return None
    try:
        result = InstrumentResult.model_validate_json(json.dumps(classified[-1].output))
    except ValidationError as error:
        run_id = classified[-1].run_id
        raise ToolError(f"the classification in run {run_id!r} is not valid") from error
    instrument = result.classification.instrument
    if instrument is InstrumentType.priced_round:
        return None
    if instrument is None:
        return "the instrument type is not settled: its clauses are listed, not scored"
    return f"the document is classified as {instrument}: its clauses are listed, not scored"


def _score(
    run: _Run, clause_id: str, clause: ExtractedClause
) -> tuple[Status, str | None, RuleResult | None]:
    if clause.status is not Status.ok:
        return clause.status, _held_reason(run, clause_id, clause), None
    if reason := _not_scored(run):
        return clause.status, reason, None
    try:
        return clause.status, None, score_clause(clause, rules_for(clause.clause_type))
    except RuleError as error:
        return Status.needs_review, str(error), None


def _held_reason(run: _Run, clause_id: str, clause: ExtractedClause) -> str | None:
    recorded = _newest_extraction(run)[clause_id].input.get("notes")
    notes = [str(note) for note in recorded] if isinstance(recorded, list) else []
    if not (clause.user_supplied or clause.user_confirmed or clause.user_left_out):
        return "; ".join(notes) or None
    still_open = attributes_to_review(clause) | {c.attribute for c in clause.conflicts}
    settled = ATTRIBUTES[clause.clause_type].model_fields.keys() - still_open
    unsettled_notes = [
        note for note in notes if settled.isdisjoint(re.findall(r"\w+", note.partition('"')[0]))
    ]
    return "; ".join([f"not settled yet: {', '.join(sorted(still_open))}", *unsettled_notes])


def _is_preference(record: TraceRecord) -> bool:
    return record.output.get("clause_type") == ClauseType.liquidation_preference


def _is_sole_series(run: _Run) -> bool:
    return sum(map(_is_preference, _newest_extraction(run).values())) == 1


def _ontology_clause(run: _Run, clause_id: str, record: TraceRecord) -> Clause | None:
    if "attributes" in record.output:
        return to_gold(_stored_clause(run, clause_id), _is_sole_series(run))
    if record.status is not Status.ok:
        return None
    try:
        return CLAUSE_ADAPTER.validate_json(json.dumps(record.output))
    except ValidationError as error:
        raise ToolError(f"clause {clause_id!r} in run {record.run_id!r} is not valid") from error


def _deal_and_choices(run: _Run) -> tuple[DealTerms | None, list[DealChoice]]:
    extracted: DealTerms | None = None
    choices: list[DealChoice] = []
    try:
        for record in run.records:
            if record.step == "extract_deal_terms":
                extracted = DealTerms.model_validate_json(json.dumps(record.output["deal"]))
                choices = []
            elif record.step == "supply_deal_term" and extracted is not None:
                name = DealTermName(str(record.input["name"]))
                value, currency = str(record.input["value"]), record.input["currency"]
                typed = typed_value(extracted, name, value, str(currency) if currency else None)
                choices.append((name, typed))
        return extracted, choices
    except (KeyError, ValueError) as error:
        raise _stale_deal(run, error) from error


def _stale_deal(run: _Run, error: Exception) -> ToolError:
    reason = f" ({error})" if isinstance(error, DealRejected) else ""
    return ToolError(
        f"the deal numbers in run {run.records[0].run_id!r} are no longer valid{reason}: "
        "extract the deal terms again"
    )


def _read_deal(run: _Run) -> DealTerms | None:
    extracted, choices = _deal_and_choices(run)
    try:
        return supply(extracted, choices) if extracted is not None else None
    except DealRejected as error:
        raise _stale_deal(run, error) from error


def _choices_given_so_far(records: list[TraceRecord]) -> tuple[DroppedChoice, ...]:
    complete = [extraction.last for extraction in _extractions(records) if _is_complete(extraction)]
    given: dict[tuple[str, str], DroppedChoice] = {}
    try:
        for record in records[complete[-1] + 1 if complete else 0 :]:
            if record.step == "confirm_value":
                choice = DroppedChoice.model_validate(
                    {key: record.input[key] for key in DroppedChoice.model_fields}
                )
                given[choice.clause_id, choice.attribute] = choice
    except (KeyError, ValidationError) as error:
        run_id = records[0].run_id
        raise ToolError(
            f"the confirmed values in run {run_id!r} are not valid: start a new run"
        ) from error
    return tuple(given.values())


def _values_given_so_far(records: list[TraceRecord]) -> tuple[SuppliedDealValue, ...]:
    given: dict[str, SuppliedDealValue] = {}
    for record in records:
        if record.step == "extract_deal_terms":
            given = {}
        elif record.step == "supply_deal_term":
            value = SuppliedDealValue.model_validate(
                {key: record.input[key] for key in SuppliedDealValue.model_fields}
            )
            given[value.name] = value
    return tuple(given.values())


def _shares_the_exit(run: _Run, clause: ExtractedClause) -> bool:
    return not _is_sole_series(run) or clause.liquidation_terms().seniority not in (
        None,
        StatedSeniority.senior_to_common,
    )


class _DealNumbers(NamedTuple):
    amounts: dict[str, Decimal]
    currency: str | None


def _numbers_from_deal(
    run: _Run, clause: ExtractedClause, given: Collection[str]
) -> _DealNumbers | str:
    absent = [name for name in ("invested", "ownership") if name not in given]
    if not absent:
        return _DealNumbers({}, None)
    if len(absent) == 1:
        return f"{absent[0]} not given: send both invested and ownership, or neither"
    deal = _read_deal(run)
    if deal is None:
        return f"{' and '.join(absent)} not given, and this run has no deal terms"
    if other := other_series(deal, clause.series):
        return f"the deal terms are about {other}, and this clause is about {clause.series}"
    invested = deal.terms[DealTermName.invested].stated
    if invested is None or DealTermName.invested in deal.missing:
        return "the invested amount is not settled"
    if deal.ownership is None:
        return str(deal.ownership_reason)
    return _DealNumbers(
        {"invested": Decimal(invested.value), "ownership": deal.ownership}, invested.currency
    )


def _number(name: str, text: str) -> Decimal:
    try:
        return Decimal(text)
    except InvalidOperation as error:
        raise ToolError(f"{name}: {text!r} is not a number") from error


@contextmanager
def _refusing_deleted_uploads() -> Iterator[None]:
    try:
        yield
    except UploadDeleted as error:
        raise ToolError(str(error)) from error


def _trace(
    d: Deps,
    step: str,
    arguments: dict[str, JsonValue],
    result: TarotModel,
    *,
    run_id: str,
    document_id: str,
    text_sha256: str | None,
    status: Status = Status.ok,
    clause_id: str | None = None,
) -> None:
    record = TraceRecord(
        run_id=run_id,
        document_id=document_id,
        clause_id=clause_id,
        step=step,
        status=status,
        input=arguments,
        output=result.model_dump(mode="json"),
        created_at=datetime.now(UTC),
        text_sha256=text_sha256,
    )
    with _refusing_deleted_uploads():
        append_trace(d.store, record, d.runs)


def _trace_clause(
    d: Deps, run: _Run, step: str, result: _ClauseResult, deal: dict[str, str] | None = None
) -> None:
    handles = result.model_dump(include={"document_id", "run_id", "clause_id"})
    _trace(
        d,
        step,
        handles | (deal or {}),
        result,
        **handles,
        text_sha256=run.text_sha256,
        status=result.status,
    )


def _uploaded_file(d: Deps, path: str, suffixes: Collection[str], named: str) -> Path:
    p = Path(path).resolve()
    # the server must not read arbitrary files on its host, only what was uploaded
    if not p.is_relative_to(d.upload_dir.resolve()):
        raise ValueError(f"{path}: outside the upload directory {d.upload_dir}")
    if not p.is_file() or p.suffix.lower() not in suffixes:
        raise ToolError(f"{path}: not an existing {named} file")
    for name, reason in (
        (QUARANTINE_FOLDER, "quarantined"),
        (PAGE_IMAGE_FOLDER, "in the folder for page images"),
    ):
        folder = d.upload_dir / name
        # samefile, because "QUARANTINE" is the same folder on a case-insensitive disk
        if folder.exists() and any(parent.samefile(folder) for parent in p.parents):
            raise ToolError(f"{p.name} is {reason} and cannot be ingested")
    return p


def _record_upload(d: Deps, p: Path, kind: UploadKind, owner_id: str) -> Upload:
    upload = Upload(kind, owner_id, str(p.relative_to(d.upload_dir.resolve())), file_hash(p))
    try:
        record_upload(d.store, upload)
    except DeletionRefused as error:
        raise ToolError(f"{owner_id!r} cannot be uploaded: {error}") from error
    return upload


def _screen_upload(d: Deps, text: str) -> PolicyResult:
    try:
        screened = d.check_policy(text, Policy.prompt_injection)
    except PolicyServiceError as error:
        log.error("upload refused: %s", error)
        raise ToolError(POLICY_DOWN_REFUSAL) from error
    if screened.flagged:
        log.warning(
            "upload flagged: policy=%s score=%s threshold=%s",
            screened.policy,
            screened.score,
            screened.threshold,
        )
    return screened


def _quarantine(d: Deps, p: Path, upload: Upload, content_hash: str) -> None:
    with _refusing_deleted_uploads(), storing(d.store, upload, accepted=False):
        if sha256_hex(p.read_bytes()) != content_hash:
            raise ToolError(f"{p.name} changed while it was being screened: upload it again")
        quarantine = d.upload_dir / QUARANTINE_FOLDER
        quarantine.mkdir(exist_ok=True)
        p.replace(quarantine / f"{quarantine_stem(upload.owner_id, content_hash)}{p.suffix}")


def _second_reader(d: Deps) -> Callable[[str], PageReading] | None:
    if d.second_ocr is None:
        return None
    return stored_page_reader(d.upload_dir / PAGE_IMAGE_FOLDER, d.second_ocr)


def _document_for_model(
    d: Deps, document_id: str, run_id: str
) -> tuple[list[TraceRecord], ParsedDocument, LlmClient]:
    if d.llm is None:
        raise ToolError("no language model is set up")
    records = _read_run(d, document_id, run_id, may_start=True)
    if records:
        _open_run(d, document_id, run_id)
    parsed = d.store.get(document_id)
    if parsed is None:
        raise ToolError(f"unknown document_id {document_id!r}: ingest it first")
    return records, parsed, d.llm


class _OcrCheckedClause(NamedTuple):
    clause: ExtractedClause
    notes: tuple[str, ...]
    readings: tuple[OcrReading, ...]


def _extract_every_type(
    d: Deps, parsed: ParsedDocument, client: LlmClient
) -> list[_OcrCheckedClause]:
    pages = parsed.document.pages
    read_again = _second_reader(d)
    checked: dict[tuple[ClauseType, ClauseSpan], _OcrCheckedClause] = {}

    def check_ocr_numbers(clause: ExtractedClause) -> ExtractedClause:
        readings: tuple[OcrReading, ...] = ()
        if read_again is None:
            clause, notes = review_ocr_numbers(clause, pages)
        else:
            clause, notes, readings = compare_ocr_numbers(clause, parsed.text, pages, read_again)
        for span in clause.spans:
            checked[clause.clause_type, span] = _OcrCheckedClause(clause, notes, readings)
        return clause

    def with_checks(clause: ExtractedClause) -> _OcrCheckedClause:
        found = [
            checked[clause.clause_type, s]
            for s in clause.spans
            if (clause.clause_type, s) in checked
        ]
        notes = dict.fromkeys(note for check in found for note in check.notes)
        return _OcrCheckedClause(
            clause, tuple(notes), tuple(r for check in found for r in check.readings)
        )

    chunks = chunk(parsed, d.variant, d.count_tokens)
    clause_types: tuple[ExtractedType, ...] = get_args(ExtractedType)
    return [
        with_checks(clause)
        for clause_type in clause_types
        for clause in extract_document(
            parsed.text,
            chunks,
            document_id=parsed.document.document_id,
            client=client,
            qdrant=d.qdrant,
            embed=d.embed,
            variant=d.variant,
            clause_type=clause_type,
            check=check_ocr_numbers,
        )
    ]


def build_server(deps_factory: Callable[[], Deps] = default_deps) -> MCPServer:
    deps = cache(deps_factory)
    # shortcut: async tools keep sqlite on one thread, but screening and embedding block the loop
    mcp = MCPServer("term-sheet-tarot")

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    async def ingest_document(
        path: str, document_id: str | None = None, run_id: str | None = None
    ) -> IngestResult:
        """Parse, chunk and index an upload. Re-using an upload's document ID replaces that upload;
        IDs of other documents, and any ID starting with "edgar-", are refused.
        If the screen flags the file as a prompt injection, the server moves it to quarantine and
        stores nothing. The status is then "quarantined", and policy holds the score.
        If already_stored is also true, the older copy is still stored and searchable.
        With a run_id the call is traced, and an unknown run_id starts a new run. A run reads one
        text: to replace the document, start a new run."""
        d = deps()
        arguments: dict[str, JsonValue] = {
            "path": path,
            "document_id": document_id,
            "run_id": run_id,
        }
        p = _uploaded_file(d, path, DOCUMENT_SUFFIXES, ".htm/.html/.txt/.pdf/.docx")
        document_id = document_id or f"upload-{sha256_hex(p.read_bytes())[:12]}"
        if document_id.lower().startswith("edgar-"):
            raise ToolError(f"{document_id!r} uses the reserved prefix 'edgar-'")
        # Store.get hides rows from older parsers, which put() would overwrite
        row = d.store.db.execute(
            "SELECT json_extract(document_json, '$.source') FROM documents WHERE document_id = ?",
            (document_id,),
        ).fetchone()
        if row is not None and row[0] != DocumentSource.UPLOAD:
            # ToolError because the MCP SDK hides the text of any other exception from the client
            raise ToolError(f"{document_id!r} belongs to a document that is not an upload")
        records = _read_run(d, document_id, run_id, may_start=True) if run_id is not None else []
        upload = _record_upload(d, p, UploadKind.document, document_id)
        try:
            parsed, cached = load_or_parse(
                d.store, p, document_id, DocumentSource.UPLOAD, ocr=d.ocr
            )
        except DocumentRejected as error:
            raise ToolError(f"{p.name} {error}") from error
        screened = _screen_upload(d, parsed.text)
        content_hash = parsed.document.content_hash
        already_stored = d.store.has_content(document_id, content_hash)
        if screened.flagged:
            _quarantine(d, p, upload, content_hash)
            quarantined = IngestResult(
                document_id=document_id,
                chunks=0,
                embedded=0,
                skipped=0,
                status="quarantined",
                policy=screened,
                already_stored=already_stored,
            )
            if run_id is not None:
                _trace(
                    d,
                    "ingest_document",
                    arguments,
                    quarantined,
                    run_id=run_id,
                    document_id=document_id,
                    text_sha256=None,
                    status=Status.needs_review,
                )
            return quarantined
        text_sha256 = sha256_hex(parsed.text)
        if any(r.text_sha256 not in (None, text_sha256) for r in records):
            raise ToolError(
                f"run {run_id!r} read a different text of document {document_id!r}: start a new run"
            )
        with _refusing_deleted_uploads(), storing(d.store, upload, accepted=True):
            if not cached:
                _save_page_images(d.upload_dir, parsed)
                d.store.put(parsed)
        chunks = chunk(parsed, d.variant, d.count_tokens)
        try:
            embedded = index_chunks(
                d.qdrant, chunks, d.embed, {}, variant=d.variant, document_ids=[document_id]
            )
        except ApiException as error:
            raise ToolError("The search index is unavailable") from error
        with _refusing_deleted_uploads():
            confirm_stored(Places(d.store, d.qdrant, d.upload_dir, d.runs), upload)
        result = IngestResult(
            document_id=document_id,
            chunks=len(chunks),
            embedded=embedded,
            skipped=len(chunks) - embedded,
            status="ok",
            policy=screened,
            already_stored=already_stored,
        )
        if run_id is not None:
            _trace(
                d,
                "ingest_document",
                arguments,
                result,
                run_id=run_id,
                document_id=document_id,
                text_sha256=text_sha256,
            )
        return result

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def search_document(
        document_id: str, query: str, k: int = 5, run_id: str | None = None
    ) -> SearchResult:
        """Dense search within one document. With the run_id of an existing run, it is traced."""
        d = deps()
        run = _open_run(d, document_id, run_id) if run_id is not None else None
        result = SearchResult(
            document_id=document_id,
            hits=search(d.qdrant, d.embed, d.variant, document_id, query, k),
        )
        if run is not None and run_id is not None:
            _trace(
                d,
                "search_document",
                {"document_id": document_id, "query": query, "k": k, "run_id": run_id},
                result,
                run_id=run_id,
                document_id=document_id,
                text_sha256=run.text_sha256,
            )
        return result

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def query_graph(document_id: str, run_id: str) -> GraphResult:
        """Match risk patterns and expansion edges for the clauses that the run has extracted.
        A clause in not_checked was not tested: finding no pattern does not mean it is safe."""
        d = deps()
        run = _open_run(d, document_id, run_id)
        clauses = {
            clause_id: _ontology_clause(run, clause_id, record)
            for clause_id, record in _newest_extraction(run).items()
        }
        checked = [clause for clause in clauses.values() if clause is not None]
        result = GraphResult(
            patterns=[
                PatternHit(id=p.id, description=p.description, reads=list(p.reads))
                for p in match_patterns(checked)
            ],
            expansions={t: sorted(expand(t)) for t in sorted({c.clause_type for c in checked})},
            not_checked=[clause_id for clause_id, clause in clauses.items() if clause is None],
        )
        _trace(
            d,
            "query_graph",
            {"document_id": document_id, "run_id": run_id},
            result,
            run_id=run_id,
            document_id=document_id,
            text_sha256=run.text_sha256,
        )
        return result

    @mcp.tool(name="score_clause", annotations=ToolAnnotations(read_only_hint=True))
    async def score_clause_tool(document_id: str, run_id: str, clause_id: str) -> ScoreResult:
        """Score the risk of a clause that the run has already extracted."""
        d = deps()
        run = _open_run(d, document_id, run_id)
        clause = _stored_clause(run, clause_id)
        status, reason, scored = _score(run, clause_id, clause)
        result = ScoreResult(
            document_id=document_id,
            run_id=run_id,
            clause_id=clause_id,
            status=status,
            reason=reason,
            result=scored,
        )
        _trace_clause(d, run, "score_clause", result)
        return result

    @mcp.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    async def confirm_value(
        document_id: str,
        run_id: str,
        clause_id: str,
        attribute: str,
        value: bool | int | float | str | list[str] | None,
    ) -> ConfirmResult:
        """Record the value that the user chose or typed for an attribute in doubt, and score the
        clause again once nothing is in doubt. Send only what the user said, never a guess. A value
        from the document keeps its quote, any other value is marked as supplied by the user. Null
        means that the document does not state the attribute. The last choice counts. Show the user
        every warning: the choice is used, although another clause says something else."""
        d = deps()
        run = _open_run(d, document_id, run_id)
        extracted = _extracted_clause(run, clause_id)
        _stored_clause(run, clause_id)
        arguments: dict[str, JsonValue] = {
            "document_id": document_id,
            "run_id": run_id,
            "clause_id": clause_id,
            "attribute": attribute,
            "value": [*value] if isinstance(value, list) else value,
        }
        other_ids = _comparable_ids(run, clause_id)
        others = [_extracted_clause(run, other) for other in other_ids]
        try:
            choice = _CHOICE.validate_python((attribute, value))
            clause = settle(extracted, [*_choices(run, clause_id), choice], run.text, others)
        except ValidationError as error:
            raise ToolError(f"{attribute}: the value is not valid") from error
        except ChoiceRejected as error:
            raise ToolError(str(error)) from error
        status, reason, scored = _score(run, clause_id, clause)
        result = ConfirmResult(
            document_id=document_id,
            run_id=run_id,
            clause_id=clause_id,
            status=status,
            reason=reason,
            result=scored,
            clause=clause,
            warnings=contradictions(clause, [_stored_clause(run, other) for other in other_ids]),
        )
        _trace(
            d,
            "confirm_value",
            arguments,
            result,
            run_id=run_id,
            document_id=document_id,
            text_sha256=run.text_sha256,
            status=status,
            clause_id=clause_id,
        )
        return result

    @mcp.tool(
        name="classify_instrument",
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False),
    )
    async def classify_instrument_tool(document_id: str, run_id: str) -> InstrumentResult:
        """Say whether the document is a priced_round, a safe or unsupported, such as a
        convertible note, with the confidence the model gave and the quote that names the type.
        Only a priced round is scored: for the others, list the clauses without scores. If the
        status is not ok, the type is not settled and no clause of the run is scored. The newest
        classification of a run counts. An unknown run_id starts a new run."""
        d = deps()
        _, parsed, client = _document_for_model(d, document_id, run_id)
        try:
            classification = classify(
                parsed.text,
                chunk(parsed, d.variant, d.count_tokens),
                client=client,
                count_tokens=d.count_tokens,
            )
        except LlmError as error:
            log.error("instrument not classified: %s", error)
            raise ToolError("the language model is unavailable: nothing was classified") from error
        result = InstrumentResult(
            document_id=document_id, run_id=run_id, classification=classification
        )
        _trace(
            d,
            "classify_instrument",
            {"document_id": document_id, "run_id": run_id},
            result,
            run_id=run_id,
            document_id=document_id,
            text_sha256=sha256_hex(parsed.text),
            status=classification.status,
        )
        return result

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    async def extract_clauses(document_id: str, run_id: str) -> ClausesResult:
        """Read the liquidation preference, anti-dilution, board composition, drag-along and
        protective provisions, each attribute with its quote. Every clause type has an entry:
        missing_evidence means the document does not state it. A clause in conflict_detected or
        needs_review is not scored until confirm_value settles it. Nothing is scored here. A new
        extraction starts fresh: dropped lists what the user had confirmed and must confirm again.
        An unknown run_id starts a new run."""
        d = deps()
        records, parsed, client = _document_for_model(d, document_id, run_id)
        dropped = _choices_given_so_far(records)
        try:
            read = _extract_every_type(d, parsed, client)
        except LlmError as error:
            log.error("clauses not read: %s", error)
            raise ToolError("the language model is unavailable: nothing was extracted") from error
        except ValueError as error:
            raise ToolError(str(error)) from error
        text_sha256 = sha256_hex(parsed.text)
        source: dict[str, JsonValue] = {
            "content_hash": parsed.document.content_hash,
            "variant": d.variant.value,
            "clauses": len(read),
        }
        for clause, notes, readings in read:
            _trace(
                d,
                "extract",
                source | ({"notes": list(notes)} if notes else {}),
                clause,
                run_id=run_id,
                document_id=document_id,
                text_sha256=text_sha256,
                status=clause.status,
                clause_id=clause.clause_id,
            )
            if readings:
                _trace(
                    d,
                    "ocr_check",
                    {"content_hash": parsed.document.content_hash},
                    _OcrCheck(readings=readings),
                    run_id=run_id,
                    document_id=document_id,
                    text_sha256=text_sha256,
                    status=Status.needs_review if notes else Status.ok,
                    clause_id=clause.clause_id,
                )
        return ClausesResult(
            document_id=document_id,
            run_id=run_id,
            clauses=tuple(
                ClauseEntry(
                    clause=clause,
                    reason=(
                        _NOT_STATED
                        if clause.status is Status.missing_evidence
                        else "; ".join(notes) or None
                    ),
                )
                for clause, notes, _ in read
            ),
            dropped=dropped,
        )

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    async def extract_deal_terms(document_id: str, run_id: str) -> DealResult:
        """Read the company name, round, series, amounts, valuation, share price and share counts
        from the document, each with its quote. missing lists every value to ask the user for. The
        user may skip any of them. Ownership is computed. An unknown run_id starts a new run. A new
        extraction starts fresh: dropped lists what the user had given and must give again."""
        d = deps()
        records, parsed, client = _document_for_model(d, document_id, run_id)
        try:
            deal, readings = extract_deal(
                parsed.text,
                chunk(parsed, d.variant, d.count_tokens),
                document_id=document_id,
                client=client,
                count_tokens=d.count_tokens,
                pages=parsed.document.pages,
                read_again=_second_reader(d),
            )
        except LlmError as error:
            log.error("deal terms not read: %s", error)
            raise ToolError("the language model is unavailable: nothing was extracted") from error
        result = DealResult(
            document_id=document_id,
            run_id=run_id,
            deal=deal,
            dropped=_values_given_so_far(records),
        )
        _trace(
            d,
            "extract_deal_terms",
            {
                "document_id": document_id,
                "run_id": run_id,
                "ocr_readings": [reading.model_dump(mode="json") for reading in readings],
            },
            result,
            run_id=run_id,
            document_id=document_id,
            text_sha256=sha256_hex(parsed.text),
            status=deal.status,
        )
        return result

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    async def supply_deal_term(
        document_id: str,
        run_id: str,
        name: DealTermName,
        value: str,
        currency: str | None = None,
    ) -> DealResult:
        """Record a deal value that the user chose or typed, for a name listed in missing. Send
        only what the user said, never a guess. A value from the document keeps its quote, any
        other value is marked as supplied by the user. currency is a code such as USD, and is
        needed only when the document does not show it. The last value counts."""
        d = deps()
        run = _open_run(d, document_id, run_id)
        arguments: dict[str, JsonValue] = {
            "document_id": document_id,
            "run_id": run_id,
            "name": name.value,
            "value": value,
            "currency": currency,
        }
        deal, choices = _deal_and_choices(run)
        if deal is None:
            raise ToolError(f"run {run_id!r} has no deal terms: call extract_deal_terms first")
        _read_deal(run)
        try:
            typed = typed_value(deal, name, value, currency)
            supplied = supply(deal, [*choices, (name, typed)])
        except DealRejected as error:
            raise ToolError(str(error)) from error
        result = DealResult(document_id=document_id, run_id=run_id, deal=supplied)
        _trace(
            d,
            "supply_deal_term",
            arguments,
            result,
            run_id=run_id,
            document_id=document_id,
            text_sha256=run.text_sha256,
            status=supplied.status,
        )
        return result

    @mcp.tool(name="simulate_payout", annotations=ToolAnnotations(read_only_hint=True))
    async def simulate_payout_tool(
        document_id: str,
        run_id: str,
        clause_id: str,
        exit_value: str,
        invested: str | None = None,
        ownership: str | None = None,
    ) -> PayoutToolResult:
        """Split an exit between the preferred holder and common, for an extracted clause.
        Send the deal numbers as strings, such as "10000000"; ownership is a share from 0 to 1.
        The exit value always comes from the user. Send both invested and ownership, or leave both
        out to use the deal terms of the run. The amounts are then in the currency of the result,
        so the exit value must be in that currency too."""
        d = deps()
        given = {"exit_value": exit_value, "invested": invested, "ownership": ownership}
        amounts = {name: _number(name, text) for name, text in given.items() if text is not None}
        run = _open_run(d, document_id, run_id)
        clause = _stored_clause(run, clause_id)
        if clause.clause_type is not ClauseType.liquidation_preference:
            raise ToolError(
                f"clause {clause_id!r} is {clause.clause_type}: "
                "only a liquidation preference has a payout"
            )
        status, reason, payout = clause.status, None, None
        currency = None
        sources: dict[str, Literal["caller", "deal_terms"]] = dict.fromkeys(amounts, "caller")
        if status is not Status.ok:
            reason = _held_reason(run, clause_id, clause)
        elif not_scored := _not_scored(run):
            reason = not_scored
        elif _shares_the_exit(run, clause):
            status, reason = Status.needs_review, _OTHER_PREFERRED
        else:
            from_deal = _numbers_from_deal(run, clause, amounts)
            if isinstance(from_deal, str):
                status, reason = Status.missing_evidence, f"payout skipped: {from_deal}"
            else:
                amounts |= from_deal.amounts
                sources |= dict.fromkeys(from_deal.amounts, "deal_terms")
                currency = from_deal.currency
        if status is Status.ok and reason is None:
            try:
                payout = simulate_payout(clause, **amounts)
            except ValidationError as error:
                problems = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()]
                raise ToolError("; ".join(problems)) from error
            except ValueError as error:
                status, reason = Status.needs_review, str(error)
        result = PayoutToolResult(
            document_id=document_id,
            run_id=run_id,
            clause_id=clause_id,
            status=status,
            reason=reason,
            result=payout,
            currency=currency,
            sources=sources,
        )
        used = {name: str(amount) for name, amount in amounts.items()}
        written = {name: text for name, text in given.items() if text is not None}
        _trace_clause(d, run, "simulate_payout", result, used | written)
        return result

    @mcp.tool(
        name="delete_document",
        annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True),
    )
    async def delete_document_tool(
        document_id: str | None = None, company_id: str | None = None
    ) -> DeletionResult:
        """Delete an upload and everything made from it: the file, any quarantined copy, page
        images, stored text, index entries and run traces. This cannot be undone, so call it only
        when the user asks for it. With a company_id instead, delete the cap table and KPI sheet of
        that company. If the status is "deletion not finished", call it again later. If it is
        "nothing found", nothing was deleted: check the ID with the user."""
        d = deps()
        places = Places(d.store, d.qdrant, d.upload_dir, d.runs)
        try:
            if document_id and company_id is None:
                return delete_document(places, document_id)
            if company_id and document_id is None:
                return delete_company_data(places, company_id)
        except DeletionRefused as error:
            raise ToolError(str(error)) from error
        raise ToolError("give either a document_id or a company_id")

    @mcp.tool(name="load_company_data")
    async def load_company_data_tool(
        path: str,
        company_id: str,
        kind: CompanyDataKind,
        mapping: dict[str, str] | None = None,
    ) -> CompanyDataResult:
        """Load an uploaded cap table or monthly KPI sheet (.csv or .xlsx). It is stored exactly as
        written, replacing the older one of this company, or rejected with every bad row and column.
        If the column names differ, suggested_mapping proposes template names: ask the user, then
        send the mapping they confirm. Never change a cell value."""
        d = deps()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", company_id):
            raise ToolError("company_id must be 1 to 64 letters, digits, dots, dashes or _")
        p = _uploaded_file(d, path, SHEET_SUFFIXES, ".csv/.xlsx")
        upload = _record_upload(d, p, UploadKind(kind), company_id)
        with p.open("rb") as file:
            content = file.read(MAX_FILE_BYTES + 1)
        try:
            grid = read_grid(content, p.suffix)
            screened = _screen_upload(d, grid_text(grid))
            if screened.flagged:
                _quarantine(d, p, upload, sha256_hex(content))
                return CompanyDataResult(company_id=company_id, kind=kind, status="quarantined")
            data = parse_company_data(grid, kind, company_id, mapping)
            with _refusing_deleted_uploads(), storing(d.store, upload, accepted=True):
                put_company_data(d.store, data, file_name=upload.file_name, content=content)
        except CompanyDataRejected as error:
            return CompanyDataResult(
                company_id=company_id,
                kind=kind,
                status="rejected",
                errors=error.errors,
                suggested_mapping=error.suggested_mapping,
            )
        except MappingRejected as error:
            raise ToolError(str(error)) from error
        return CompanyDataResult(
            company_id=company_id,
            kind=kind,
            status="ok",
            rows=len(data.months if isinstance(data, KpiSeries) else data.rows),
            too_short_to_forecast=(
                data.too_short_to_forecast if isinstance(data, KpiSeries) else None
            ),
        )

    @mcp.tool(name="forecast_market", annotations=ToolAnnotations(read_only_hint=True))
    async def forecast_market_tool(
        series_id: str, horizon: int, document_id: str | None = None, run_id: str | None = None
    ) -> MarketForecastResult:
        """Forecast a venture-market series, such as down_round_share, for the next quarters: 21
        quantiles per quarter, beside a seasonal naive baseline. It describes the market, not this
        company. With the document_id and run_id of an existing run, the call is traced."""
        d = deps()
        if (document_id is None) != (run_id is None):
            raise ToolError("give document_id and run_id together, or neither")
        run = None
        if document_id is not None and run_id is not None:
            run = _open_run(d, document_id, run_id)
        if d.load_forecaster is None:
            raise ToolError("no forecasting model is set up")
        load = d.load_forecaster

        def model(values: Sequence[float], quarters: int) -> list[list[float]]:
            try:
                return load()(values, quarters)
            except (ImportError, OSError, RuntimeError) as error:
                log.error("market forecast failed: %s", error)
                raise ToolError("the forecasting model is not available") from error

        try:
            forecast = forecast_market(series_id, horizon, model, d.market_data)
        except (FileNotFoundError, MarketDataError, ValueError) as error:
            raise ToolError(str(error)) from error
        found = forecast is not None
        result = MarketForecastResult(
            status=Status.ok if found else Status.missing_evidence,
            reason=None if found else f"there is no market series {series_id!r}",
            forecast=forecast,
        )
        if run is not None and document_id is not None and run_id is not None:
            _trace(
                d,
                "forecast_market",
                {
                    "series_id": series_id,
                    "horizon": horizon,
                    "document_id": document_id,
                    "run_id": run_id,
                },
                result,
                run_id=run_id,
                document_id=document_id,
                text_sha256=run.text_sha256,
                status=result.status,
            )
        return result

    return mcp
