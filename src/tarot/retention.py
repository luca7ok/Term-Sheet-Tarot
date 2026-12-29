import hashlib
import json
import logging
import os
import shutil
import sqlite3
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Literal, NamedTuple

import httpx
from pydantic import Field
from qdrant_client import QdrantClient, models
from qdrant_client.common.client_exceptions import QdrantException
from qdrant_client.http.exceptions import ApiException

from tarot import traces
from tarot.ingest import company
from tarot.ingest.index import index_chunks
from tarot.ingest.parse import PAGE_IMAGE_FOLDER, Store
from tarot.schemas import ChunkingVariant, DocumentSource
from tarot.schemas.base import TarotModel, sha256_hex

KEPT_FOR = timedelta(days=30)
QUARANTINE_FOLDER = "quarantine"
DOCUMENT_SUFFIXES = {".htm", ".html", ".txt", ".pdf", ".docx"}

log = logging.getLogger(__name__)


class OwnerKind(StrEnum):
    document = "document"
    company = "company"


_SUFFIXES = {
    OwnerKind.document: frozenset(DOCUMENT_SUFFIXES),
    OwnerKind.company: frozenset(company.SUFFIXES),
}
_DATA_TABLE = {
    OwnerKind.document: ("documents", "document_id"),
    OwnerKind.company: ("company_data", "company_id"),
}
_TABLES = (
    "CREATE TABLE IF NOT EXISTS uploads (kind TEXT, owner_id TEXT, file_name TEXT,"
    " content_hash TEXT, uploaded_at TEXT, PRIMARY KEY (kind, owner_id, file_name, content_hash))",
    "CREATE TABLE IF NOT EXISTS unfinished_deletions (kind TEXT, owner_id TEXT, started_at TEXT,"
    " PRIMARY KEY (kind, owner_id))",
    company.TABLE,
)


class Places(NamedTuple):
    store: Store
    qdrant: QdrantClient
    upload_dir: Path
    runs: Path


class DeletionRefused(ValueError):
    pass


class DeletionResult(TarotModel):
    status: Literal["deleted", "deletion not finished"]
    files: int = Field(ge=0, description="Uploads and quarantined copies")
    page_images: int = Field(ge=0)
    index_entries: int = Field(ge=0)
    runs: int = Field(ge=0)
    database_rows: int = Field(ge=0)
    unfinished: tuple[str, ...] = Field(
        default=(), description="What could not be deleted. Delete again to complete it"
    )


class ExpiryResult(TarotModel):
    deleted: int
    not_finished: int
    leftover_files: int = Field(description="Old files that no stored upload refers to")


def _tables(store: Store) -> sqlite3.Connection:
    with store.db:
        for table in _TABLES:
            store.db.execute(table)
    return store.db


def file_hash(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def quarantine_prefix(owner_id: str) -> str:
    return f"{sha256_hex(owner_id)[:12]}-"


def record_upload(
    store: Store, kind: OwnerKind, owner_id: str, *, file_name: str, content_hash: str
) -> None:
    db = _tables(store)
    if (kind, owner_id) in unfinished_deletions(store):
        raise DeletionRefused("its deletion is not finished: delete it again first")
    with db:
        db.execute(
            "INSERT OR IGNORE INTO uploads VALUES (?, ?, ?, ?, ?)",
            (kind, owner_id, file_name, content_hash, datetime.now(UTC).isoformat()),
        )


def unfinished_deletions(store: Store) -> list[tuple[OwnerKind, str]]:
    rows = _tables(store).execute(
        "SELECT kind, owner_id FROM unfinished_deletions ORDER BY started_at"
    )
    return [(OwnerKind(kind), owner_id) for kind, owner_id in rows]


def _check_is_an_upload(store: Store, document_id: str) -> None:
    row = store.db.execute(
        "SELECT json_extract(document_json, '$.source') FROM documents WHERE document_id = ?",
        (document_id,),
    ).fetchone()
    stored_elsewhere = row is not None and row[0] != DocumentSource.UPLOAD
    if stored_elsewhere or document_id.lower().startswith("edgar-"):
        raise DeletionRefused("only an uploaded document can be deleted")


class _Hashes(NamedTuple):
    own: set[str]
    of_others: set[str]
    own_files: set[tuple[str, str]]
    files_of_others: set[tuple[str, str]]


def _hashes(db: sqlite3.Connection, kind: OwnerKind, owner_id: str) -> _Hashes:
    found = _Hashes(set(), set(), set(), set())
    for row_kind, (table, column) in _DATA_TABLE.items():
        for row_owner, content_hash in db.execute(f"SELECT {column}, content_hash FROM {table}"):
            is_own = (row_kind, row_owner) == (kind, owner_id)
            (found.own if is_own else found.of_others).add(content_hash)
    for row_kind, row_owner, name, content_hash in db.execute(
        "SELECT kind, owner_id, file_name, content_hash FROM uploads"
    ):
        is_own = (row_kind, row_owner) == (kind, owner_id)
        (found.own if is_own else found.of_others).add(content_hash)
        (found.own_files if is_own else found.files_of_others).add((name, content_hash))
    return found


def _plain_uploads(upload_dir: Path) -> Iterator[tuple[Path, str]]:
    kept_apart = {QUARANTINE_FOLDER, PAGE_IMAGE_FOLDER}
    for path in sorted(upload_dir.rglob("*")):
        name = path.relative_to(upload_dir)
        if name.parts[0] not in kept_apart and path.is_file():
            yield path, str(name)


def _delete_files(places: Places, kind: OwnerKind, owner_id: str, hashes: _Hashes) -> int:
    count = 0
    for path, name in _plain_uploads(places.upload_dir):
        content_hash = file_hash(path)
        file = (name, content_hash)
        is_shared = content_hash in hashes.of_others and file not in hashes.own_files
        if content_hash in hashes.own and file not in hashes.files_of_others and not is_shared:
            path.unlink()
            count += 1
    for path in sorted(
        (places.upload_dir / QUARANTINE_FOLDER).glob(f"{quarantine_prefix(owner_id)}*")
    ):
        if path.suffix.lower() in _SUFFIXES[kind]:
            path.unlink()
            count += 1
    return count


def _delete_page_images(places: Places, hashes: _Hashes) -> int:
    count = 0
    for content_hash in hashes.own - hashes.of_others:
        for path in sorted((places.upload_dir / PAGE_IMAGE_FOLDER).glob(f"{content_hash}-page-*")):
            path.unlink()
            count += 1
    return count


def _no_embedding(texts: list[str]) -> list[list[float]]:
    raise RuntimeError("a deletion embeds nothing")


def _delete_index_entries(places: Places, document_id: str) -> int:
    count = 0
    own = models.Filter(
        must=[models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id))]
    )
    for variant in ChunkingVariant:
        name = f"chunks_{variant}"
        if places.qdrant.collection_exists(name):
            count += places.qdrant.count(name, count_filter=own, exact=True).count
            index_chunks(
                places.qdrant, [], _no_embedding, {}, variant=variant, document_ids=[document_id]
            )
    return count


def _belongs_to(trace: bytes, document_id: str) -> bool:
    if json.dumps(document_id, ensure_ascii=False)[1:-1].encode() not in trace:
        return False
    owners = set()
    for line in trace.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            owners.add(record.get("document_id"))
    return document_id in owners or not owners


def _delete_runs(places: Places, document_id: str) -> int:
    count = 0
    for trace in sorted(places.runs.glob("*/trace.jsonl")):
        if _belongs_to(trace.read_bytes(), document_id):
            shutil.rmtree(trace.parent)
            count += 1
    return count


def _delete_rows(db: sqlite3.Connection, kind: OwnerKind, owner_id: str) -> int:
    table, column = _DATA_TABLE[kind]
    owner = (kind, owner_id)
    with db:
        count = db.execute(f"DELETE FROM {table} WHERE {column} = ?", (owner_id,)).rowcount
        db.execute("DELETE FROM uploads WHERE kind = ? AND owner_id = ?", owner)
    db.execute("VACUUM")
    with db:
        db.execute("DELETE FROM unfinished_deletions WHERE kind = ? AND owner_id = ?", owner)
    return count


def _delete(places: Places, kind: OwnerKind, owner_id: str) -> DeletionResult:
    db = _tables(places.store)
    if kind is OwnerKind.document:
        _check_is_an_upload(places.store, owner_id)
    started = datetime.now(UTC).isoformat()
    with db:
        db.execute(
            "INSERT OR IGNORE INTO unfinished_deletions VALUES (?, ?, ?)",
            (kind, owner_id, started),
        )
    hashes = _hashes(db, kind, owner_id)
    counts = {"index_entries": 0, "runs": 0, "page_images": 0, "files": 0, "database_rows": 0}
    steps: dict[str, Callable[[], int]] = {
        "page_images": lambda: _delete_page_images(places, hashes),
        "files": lambda: _delete_files(places, kind, owner_id, hashes),
    }
    if kind is OwnerKind.document:
        steps["index_entries"] = lambda: _delete_index_entries(places, owner_id)
        steps["runs"] = lambda: _delete_runs(places, owner_id)
    unfinished = []
    for name, step in steps.items():
        try:
            counts[name] = step()
        except (
            ApiException,
            QdrantException,
            httpx.HTTPError,
            OSError,
            RuntimeError,
            ValueError,
        ) as error:
            log.error("deletion step %s failed: %s", name, type(error).__name__)
            unfinished.append(name)
    if not unfinished:
        counts["database_rows"] = _delete_rows(db, kind, owner_id)
    result = DeletionResult(
        status="deletion not finished" if unfinished else "deleted",
        unfinished=tuple(unfinished),
        **counts,
    )
    log.info("%s at %s: %s", result.status, datetime.now(UTC).isoformat(), counts)
    return result


def delete_document(places: Places, document_id: str) -> DeletionResult:
    return _delete(places, OwnerKind.document, document_id)


def delete_company_data(places: Places, company_id: str) -> DeletionResult:
    return _delete(places, OwnerKind.company, company_id)


def _record_older_rows(db: sqlite3.Connection, now: datetime) -> None:
    with db:
        for kind, (table, column) in _DATA_TABLE.items():
            only_uploads = (
                "AND json_extract(document_json, '$.source') = 'upload'"
                if kind is OwnerKind.document
                else ""
            )
            db.execute(
                f"INSERT INTO uploads SELECT ?, {column}, '', content_hash, ? FROM {table}"
                f" WHERE {column} NOT IN (SELECT owner_id FROM uploads WHERE kind = ?)"
                f" {only_uploads} GROUP BY {column}",
                (kind, now.isoformat(), kind),
            )


def _delete_leftovers(places: Places, now: datetime) -> int:
    db = _tables(places.store)
    recorded = set(db.execute("SELECT file_name, content_hash FROM uploads"))
    hashes = {row[0] for row in db.execute("SELECT content_hash FROM uploads")}
    prefixes = {quarantine_prefix(row[0]) for row in db.execute("SELECT owner_id FROM uploads")}
    old = []
    for path, name in _plain_uploads(places.upload_dir):
        is_upload = any(path.suffix.lower() in suffixes for suffixes in _SUFFIXES.values())
        if is_upload and (name, file_hash(path)) not in recorded:
            old.append(path)
    for path in (places.upload_dir / QUARANTINE_FOLDER).glob("*"):
        if not any(path.name.startswith(prefix) for prefix in prefixes):
            old.append(path)
    for path in (places.upload_dir / PAGE_IMAGE_FOLDER).glob("*-page-*.png"):
        if path.name.split("-page-")[0] not in hashes:
            old.append(path)
    count = 0
    for path in old:
        if path.is_file() and now.timestamp() - path.stat().st_mtime >= KEPT_FOR.total_seconds():
            path.unlink()
            count += 1
    return count


def expire_uploads(places: Places, now: datetime) -> ExpiryResult:
    db = _tables(places.store)
    _record_older_rows(db, now)
    due = unfinished_deletions(places.store)
    for kind, owner_id, uploaded_at in db.execute(
        "SELECT kind, owner_id, MAX(uploaded_at) FROM uploads GROUP BY kind, owner_id"
    ).fetchall():
        is_old = now - datetime.fromisoformat(uploaded_at) >= KEPT_FOR
        if is_old and (kind, owner_id) not in due:
            due.append((OwnerKind(kind), owner_id))
    finished = [_delete(places, kind, owner_id).status == "deleted" for kind, owner_id in due]
    return ExpiryResult(
        deleted=finished.count(True),
        not_finished=finished.count(False),
        leftover_files=_delete_leftovers(places, now),
    )


def _missing(name: str, setting: str) -> str:
    return f"error: {name} does not exist: set {setting} to its absolute path"


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    database = Path(os.environ.get("TAROT_DB", "data/tarot.db"))
    upload_dir = Path(os.environ.get("TAROT_UPLOAD_DIR", "data/uploads"))
    no_runs = None if traces.RUNS.is_dir() else _missing("the runs folder", traces.RUNS_SETTING)
    if not database.is_file():
        raise SystemExit(_missing("the database", "TAROT_DB"))
    if not upload_dir.is_dir():
        raise SystemExit(_missing("the upload folder", "TAROT_UPLOAD_DIR"))
    if no_runs and traces.RUNS_SETTING in os.environ:
        raise SystemExit(no_runs)
    places = Places(
        Store(database),
        QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333")),
        upload_dir,
        traces.RUNS,
    )
    result = expire_uploads(places, datetime.now(UTC))
    print(result.model_dump_json())
    if no_runs and result.deleted:
        raise SystemExit(f"{no_runs}, then run this again to delete the run traces")
    return 1 if result.not_finished else 0


if __name__ == "__main__":
    sys.exit(main())
