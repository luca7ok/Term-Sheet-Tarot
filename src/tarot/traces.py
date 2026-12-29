import json
import os
import re
from datetime import datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from tarot.schemas import RunId, TraceRecord

RUNS_SETTING = "TAROT_RUNS_DIR"
RUNS = Path(os.environ.get(RUNS_SETTING, "runs"))
_DOCUMENT_ID = re.compile(rb'"document_id":("(?:[^"\\]|\\.)*")')
_RUN_ID: TypeAdapter[str] = TypeAdapter(RunId)


def _trace_path(run_id: str, root: Path) -> Path:
    return root / _RUN_ID.validate_python(run_id) / "trace.jsonl"


def _readable_line(record: TraceRecord) -> str:
    line = TraceRecord.model_validate(record.model_dump()).model_dump_json()
    TraceRecord.model_validate_json(line)
    return line


# shortcut: one writer per run_id and no fsync; add a file lock for parallel writers,
# fsync if traces must survive power loss
def append(record: TraceRecord, root: Path = RUNS) -> None:
    line = _readable_line(record)
    path = _trace_path(record.run_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as file:
        file.write(line.encode() + b"\n")


def read(run_id: str, root: Path = RUNS) -> list[TraceRecord]:
    path = _trace_path(run_id, root)
    if not path.is_file():
        raise FileNotFoundError(f"unknown run_id {run_id!r}: no trace at {path}")
    with path.open("rb") as file:
        lines = file.readlines() or [b""]
    records = []
    for number, line in enumerate(lines, start=1):
        try:
            record = TraceRecord.model_validate_json(line)
        except ValidationError as error:
            raise ValueError(f"{path} line {number} is corrupt: {error}") from error
        if not line.endswith(b"\n"):
            raise ValueError(f"{path} line {number} is corrupt: truncated, no final newline")
        if record.run_id != run_id:
            raise ValueError(f"{path} line {number} is corrupt: run_id is {record.run_id!r}")
        records.append(record)
    return records


def _document_and_time(line: bytes) -> tuple[object, object]:
    try:
        record = json.loads(line)
        return record["document_id"], record["created_at"]
    except (ValueError, KeyError, TypeError):
        found = _DOCUMENT_ID.search(line)
    try:
        return json.loads(found[1]) if found else None, None
    except ValueError:
        return None, None


def newest_records(trace: bytes) -> dict[str, datetime | None]:
    newest: dict[str, datetime | None] = {}
    for line in trace.splitlines():
        document_id, created_at = _document_and_time(line)
        if not isinstance(document_id, str):
            continue
        try:
            time = datetime.fromisoformat(str(created_at))
        except ValueError:
            time = None
        known = newest.get(document_id)
        if time is None or time.tzinfo is None:
            newest.setdefault(document_id, None)
        elif known is None or time > known:
            newest[document_id] = time
    return newest


def belongs_to_another_document(run_id: str, document_id: str, root: Path = RUNS) -> bool:
    path = _trace_path(run_id, root)
    return path.is_file() and bool(newest_records(path.read_bytes()).keys() - {document_id})
