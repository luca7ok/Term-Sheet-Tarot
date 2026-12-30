import contextlib
import hashlib
import logging
import os
import shutil
import sqlite3
import sys
from collections.abc import Callable, Iterable, Iterator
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
from tarot.schemas import ChunkingVariant, DocumentSource, TraceRecord
from tarot.schemas.base import TarotModel, sha256_hex

KEPT_FOR = timedelta(days=30)
QUARANTINE_FOLDER = "quarantine"
DOCUMENT_SUFFIXES = {".htm", ".html", ".txt", ".pdf", ".docx"}

log = logging.getLogger(__name__)


class UploadKind(StrEnum):
    document = "document"
    cap_table = "cap_table"
    kpi = "kpi"


_SUFFIXES = {
    UploadKind.document: frozenset(DOCUMENT_SUFFIXES),
    UploadKind.cap_table: frozenset(company.SUFFIXES),
    UploadKind.kpi: frozenset(company.SUFFIXES),
}
_TABLES = (
    "CREATE TABLE IF NOT EXISTS uploads (kind TEXT, owner_id TEXT, file_name TEXT,"
    " content_hash TEXT, uploaded_at TEXT, accepted INTEGER DEFAULT 0, deleting INTEGER DEFAULT 0,"
    " PRIMARY KEY (kind, owner_id, file_name, content_hash))",
    "CREATE TABLE IF NOT EXISTS unfinished_deletions (kind TEXT, owner_id TEXT, started_at TEXT,"
    " PRIMARY KEY (kind, owner_id))",
    "CREATE TABLE IF NOT EXISTS deletions (id_hash TEXT PRIMARY KEY, deleted_at TEXT)",
    company.TABLE,
)
_STORED_UPLOADS = (
    "SELECT 'document' AS kind, document_id AS owner_id, content_hash FROM documents"
    " WHERE json_extract(document_json, '$.source') = 'upload'"
    " UNION ALL SELECT kind, company_id, content_hash FROM company_data"
)
_STEP_ERRORS = (
    ApiException,
    QdrantException,
    httpx.HTTPError,
    sqlite3.Error,
    OSError,
    RuntimeError,
    ValueError,
)


class Places(NamedTuple):
    store: Store
    qdrant: QdrantClient
    upload_dir: Path
    runs: Path


class Upload(NamedTuple):
    kind: UploadKind
    owner_id: str
    file_name: str
    content_hash: str


class DeletionRefused(ValueError):
    pass


class UploadDeleted(ValueError):
    pass


class DeletionResult(TarotModel):
    status: Literal["deleted", "deletion not finished", "nothing found"]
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
    leftover_files: int = Field(
        description="Old files, and traces of deleted documents, that no stored upload refers to"
    )


def _tables(store: Store) -> sqlite3.Connection:
    for table in _TABLES:
        store.db.execute(table)
    return store.db


def file_hash(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def quarantine_prefix(owner_id: str) -> str:
    return f"{sha256_hex(owner_id)[:12]}-"


def quarantine_stem(owner_id: str, content_hash: str) -> str:
    return f"{quarantine_prefix(owner_id)}{content_hash[:12]}"


def _id_hash(kind: UploadKind, owner_id: str) -> str:
    return sha256_hex(f"{kind}:{owner_id}")


def _exists(db: sqlite3.Connection, query: str, *values: str) -> bool:
    return db.execute(f"SELECT EXISTS ({query})", values).fetchone()[0] == 1


def _is_being_deleted(db: sqlite3.Connection, kind: UploadKind, owner_id: str) -> bool:
    query = "SELECT 1 FROM unfinished_deletions WHERE kind = ? AND owner_id = ?"
    return _exists(db, query, kind, owner_id)


def record_upload(store: Store, upload: Upload) -> None:
    _tables(store)
    with store.writing() as db:
        if _is_being_deleted(db, upload.kind, upload.owner_id):
            raise DeletionRefused("its deletion is not finished: delete it again first")
        db.execute(
            "INSERT INTO uploads (kind, owner_id, file_name, content_hash, uploaded_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE"
            " SET uploaded_at = excluded.uploaded_at, deleting = 0 WHERE deleting",
            (*upload, datetime.now(UTC).isoformat()),
        )


def has_upload_record(store: Store, file_name: str) -> bool:
    return _exists(_tables(store), "SELECT 1 FROM uploads WHERE file_name = ?", file_name)


def discard_upload(store: Store, file_name: str) -> None:
    """Forgets one upload that was never accepted. The caller then removes its file."""
    with store.writing() as db:
        db.execute(
            "DELETE FROM uploads WHERE kind = ? AND file_name = ? AND NOT accepted",
            (UploadKind.document, file_name),
        )


def _has_uploads(db: sqlite3.Connection, kind: UploadKind, owner_id: str) -> bool:
    return _exists(db, "SELECT 1 FROM uploads WHERE kind = ? AND owner_id = ?", kind, owner_id)


def _was_deleted(db: sqlite3.Connection, kind: UploadKind, owner_id: str) -> bool:
    return _exists(db, "SELECT 1 FROM deletions WHERE id_hash = ?", _id_hash(kind, owner_id))


def _is_recorded(db: sqlite3.Connection, upload: Upload) -> bool:
    query = (
        "SELECT 1 FROM uploads WHERE kind = ? AND owner_id = ? AND file_name = ?"
        " AND content_hash = ? AND NOT deleting"
    )
    return _exists(db, query, *upload) and not _is_being_deleted(db, upload.kind, upload.owner_id)


def _deleted_during_upload(upload: Upload) -> UploadDeleted:
    return UploadDeleted(f"{upload.owner_id!r} was deleted during the upload: upload it again")


@contextlib.contextmanager
def storing(store: Store, upload: Upload, *, accepted: bool) -> Iterator[None]:
    with store.writing() as db:
        if not _is_recorded(db, upload):
            raise _deleted_during_upload(upload)
        yield
        if accepted:
            db.execute(
                "UPDATE uploads SET accepted = 1 WHERE kind = ? AND owner_id = ? AND file_name = ?"
                " AND content_hash = ?",
                upload,
            )


def confirm_stored(places: Places, upload: Upload) -> None:
    kind, owner_id = upload.kind, upload.owner_id
    with places.store.writing() as db:
        if _is_recorded(db, upload):
            return
        is_replaced = _has_uploads(db, kind, owner_id) and not _is_being_deleted(db, kind, owner_id)
        if not is_replaced:
            _open_deletion(db, kind, owner_id)
    if not is_replaced:
        _finish(places, kind, owner_id)
    raise _deleted_during_upload(upload)


def append_trace(store: Store, record: TraceRecord, runs: Path) -> None:
    if _is_a_filing(store.db, record.document_id):
        traces.append(record, runs)
        return
    _tables(store)
    with store.writing() as db:
        if not _is_still_stored(db, record.document_id, record.text_sha256):
            raise UploadDeleted(
                f"document {record.document_id!r} was deleted: this run was not recorded"
            )
        traces.append(record, runs)


def _is_still_stored(db: sqlite3.Connection, document_id: str, text_sha256: str | None) -> bool:
    if _is_being_deleted(db, UploadKind.document, document_id):
        return False
    row = db.execute("SELECT text FROM documents WHERE document_id = ?", (document_id,)).fetchone()
    if text_sha256 is None:
        return row is not None or _has_uploads(db, UploadKind.document, document_id)
    if row is None:
        return False
    was_deleted = _was_deleted(db, UploadKind.document, document_id)
    return not was_deleted or sha256_hex(row[0]) == text_sha256


def unfinished_deletions(store: Store) -> list[tuple[UploadKind, str]]:
    rows = _tables(store).execute(
        "SELECT kind, owner_id FROM unfinished_deletions ORDER BY started_at"
    )
    return [(UploadKind(kind), owner_id) for kind, owner_id in rows]


def _is_a_filing(db: sqlite3.Connection, document_id: str) -> bool:
    row = db.execute(
        "SELECT json_extract(document_json, '$.source') FROM documents WHERE document_id = ?",
        (document_id,),
    ).fetchone()
    stored_elsewhere = row is not None and row[0] != DocumentSource.UPLOAD
    return stored_elsewhere or document_id.lower().startswith("edgar-")


class _Scope(NamedTuple):
    kind: UploadKind
    hashes: set[str]
    files: set[tuple[str, str]]
    copies: str
    kept_hashes: set[str]
    kept_files: set[tuple[str, str]]
    kept_copies: tuple[str, ...]


def _uploads(db: sqlite3.Connection, condition: str, *values: str) -> list[Upload]:
    rows = db.execute(
        f"SELECT kind, owner_id, file_name, content_hash FROM uploads WHERE {condition}", values
    )
    return [Upload(UploadKind(kind), *rest) for kind, *rest in rows]


def _scope(
    store: Store, kind: UploadKind, own: Iterable[Upload], copies: str, owner_id: str | None = None
) -> _Scope:
    own_hashes = {upload.content_hash for upload in own}
    kept = _uploads(store.db, "NOT deleting")
    kept_hashes = {upload.content_hash for upload in kept}
    being_deleted = unfinished_deletions(store)
    for row_kind, row_owner, content_hash in store.db.execute(_STORED_UPLOADS):
        if (row_kind, row_owner) == (kind, owner_id):
            own_hashes.add(content_hash)
        elif (row_kind, row_owner) not in being_deleted:
            kept_hashes.add(content_hash)
    return _Scope(
        kind=kind,
        hashes=own_hashes,
        files={(upload.file_name, upload.content_hash) for upload in own},
        copies=copies,
        kept_hashes=kept_hashes,
        kept_files={(upload.file_name, upload.content_hash) for upload in kept},
        kept_copies=tuple(quarantine_stem(u.owner_id, u.content_hash) for u in kept),
    )


def _plain_uploads(
    upload_dir: Path, on_error: Callable[[OSError], None]
) -> Iterator[tuple[Path, str]]:
    if not upload_dir.is_dir():
        raise NotADirectoryError("the upload folder does not exist")
    kept_apart = {QUARANTINE_FOLDER, PAGE_IMAGE_FOLDER}
    for folder, folders, names in os.walk(upload_dir, onerror=on_error):
        if Path(folder) == upload_dir:
            folders[:] = [name for name in folders if name not in kept_apart]
        for name in sorted(names):
            path = Path(folder, name)
            try:
                is_file = path.is_file()
            except OSError as error:
                on_error(error)
                continue
            if is_file:
                yield path, str(path.relative_to(upload_dir))


def _log_unreadable(error: OSError) -> None:
    log.error("an upload could not be read: %s", type(error).__name__)


def _unlink(path: Path) -> int:
    try:
        path.unlink()
    except FileNotFoundError:
        return 0
    return 1


def _remove_empty_folders(upload_dir: Path, path: Path) -> None:
    for folder in path.parents:
        if folder == upload_dir or (folder.is_dir() and any(folder.iterdir())):
            return
        if folder.is_dir():
            folder.rmdir()


def _delete_files(places: Places, scope: _Scope) -> int:
    count = 0
    own_paths = {name: places.upload_dir / name for name, _ in scope.files if name}
    has_unnamed_file = bool(scope.hashes - {hash_ for name, hash_ in scope.files if name})
    unreadable: list[OSError] = []
    blocked: list[OSError] = []
    for path, name in list(_plain_uploads(places.upload_dir, unreadable.append)):
        try:
            content_hash = file_hash(path)
        except FileNotFoundError:
            continue
        except OSError as error:
            (blocked if name in own_paths else unreadable).append(error)
            continue
        file = (name, content_hash)
        is_shared = content_hash in scope.kept_hashes and file not in scope.files
        if content_hash in scope.hashes and file not in scope.kept_files and not is_shared:
            count += _unlink(path)
            _remove_empty_folders(places.upload_dir, path)
    for path in sorted((places.upload_dir / QUARANTINE_FOLDER).glob(f"{scope.copies}*")):
        is_kept = path.name.startswith(scope.kept_copies)
        if path.suffix.lower() in _SUFFIXES[scope.kind] and not is_kept:
            count += _unlink(path)
    for path in own_paths.values():
        with contextlib.suppress(FileNotFoundError):
            path.stat()
        _remove_empty_folders(places.upload_dir, path)
    for failure in unreadable:
        _log_unreadable(failure)
    if has_unnamed_file:
        blocked += unreadable
    if blocked:
        raise blocked[0]
    return count


def _delete_page_images(places: Places, scope: _Scope) -> int:
    folder = places.upload_dir / PAGE_IMAGE_FOLDER
    return sum(
        _unlink(path)
        for content_hash in scope.hashes - scope.kept_hashes
        for path in sorted(folder.glob(f"{content_hash}-page-*"))
    )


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


def _delete_runs(places: Places, document_id: str) -> int:
    count = 0
    for trace in sorted(places.runs.glob("*/trace.jsonl")):
        if document_id in traces.newest_records(trace.read_bytes()):
            shutil.rmtree(trace.parent)
            count += 1
    return count


def _remember(store: Store, kind: UploadKind, owner_id: str) -> int:
    with store.writing() as db:
        db.execute(
            "INSERT OR REPLACE INTO deletions VALUES (?, ?)",
            (_id_hash(kind, owner_id), datetime.now(UTC).isoformat()),
        )
    return 0


def _delete_rows(store: Store, kind: UploadKind, owner_id: str, *, found: bool) -> int:
    owner = (kind, owner_id)
    with store.writing() as db:
        if not _is_being_deleted(db, kind, owner_id):
            return 0
        if kind is UploadKind.document:
            data = db.execute("DELETE FROM documents WHERE document_id = ?", (owner_id,))
        else:
            data = db.execute("DELETE FROM company_data WHERE kind = ? AND company_id = ?", owner)
        db.execute("DELETE FROM uploads WHERE kind = ? AND owner_id = ? AND deleting", owner)
        if found:
            _remember(store, kind, owner_id)
    if found:
        store.db.execute("VACUUM")
    with store.writing() as db:
        db.execute("DELETE FROM unfinished_deletions WHERE kind = ? AND owner_id = ?", owner)
    return data.rowcount


def _open_deletion(db: sqlite3.Connection, kind: UploadKind, owner_id: str) -> None:
    db.execute(
        "INSERT OR IGNORE INTO unfinished_deletions VALUES (?, ?, ?)",
        (kind, owner_id, datetime.now(UTC).isoformat()),
    )


def _database_failed(error: sqlite3.Error) -> DeletionResult:
    log.error("deletion step database_rows failed: %s", type(error).__name__)
    return DeletionResult(
        status="deletion not finished",
        files=0,
        page_images=0,
        index_entries=0,
        runs=0,
        database_rows=0,
        unfinished=("database_rows",),
    )


def _finish(places: Places, kind: UploadKind, owner_id: str) -> DeletionResult:
    store = places.store
    try:
        own = _uploads(store.db, "kind = ? AND owner_id = ? AND deleting", kind, owner_id)
        scope = _scope(store, kind, own, quarantine_prefix(owner_id), owner_id)
        was_known = bool(scope.hashes) or _was_deleted(store.db, kind, owner_id)
    except sqlite3.Error as error:
        return _database_failed(error)
    counts = {"index_entries": 0, "runs": 0, "page_images": 0, "files": 0, "database_rows": 0}
    unfinished = []

    def attempt(name: str, step: Callable[[], int]) -> None:
        try:
            counts[name] = step()
        except _STEP_ERRORS as error:
            log.error("deletion step %s failed: %s", name, type(error).__name__)
            unfinished.append(name)

    attempt("page_images", lambda: _delete_page_images(places, scope))
    attempt("files", lambda: _delete_files(places, scope))
    if kind is UploadKind.document:
        attempt("index_entries", lambda: _delete_index_entries(places, owner_id))
        attempt("runs", lambda: _delete_runs(places, owner_id))
    found = was_known or any(counts.values())
    if not unfinished:
        attempt("database_rows", lambda: _delete_rows(store, kind, owner_id, found=found))
    elif found:
        attempt("database_rows", lambda: _remember(store, kind, owner_id))
    finished: Literal["deleted", "nothing found"] = "deleted" if found else "nothing found"
    result = DeletionResult(
        status="deletion not finished" if unfinished else finished,
        unfinished=tuple(unfinished),
        **counts,
    )
    log.info("%s at %s: %s", result.status, datetime.now(UTC).isoformat(), counts)
    return result


def _delete(places: Places, kinds: tuple[UploadKind, ...], owner_id: str) -> list[DeletionResult]:
    try:
        _tables(places.store)
        with places.store.writing() as db:
            if UploadKind.document in kinds and _is_a_filing(db, owner_id):
                raise DeletionRefused("only an uploaded document can be deleted")
            for kind in kinds:
                _open_deletion(db, kind, owner_id)
                db.execute(
                    "UPDATE uploads SET deleting = 1 WHERE kind = ? AND owner_id = ?",
                    (kind, owner_id),
                )
    except sqlite3.Error as error:
        return [_database_failed(error)]
    return [_finish(places, kind, owner_id) for kind in kinds]


def delete_document(places: Places, document_id: str) -> DeletionResult:
    return _delete(places, (UploadKind.document,), document_id)[0]


def delete_company_data(places: Places, company_id: str) -> DeletionResult:
    results = _delete(places, (UploadKind.cap_table, UploadKind.kpi), company_id)
    statuses = {result.status for result in results}
    return DeletionResult(
        status=next(
            status
            for status in ("deletion not finished", "deleted", "nothing found")
            if status in statuses
        ),
        files=sum(result.files for result in results),
        page_images=sum(result.page_images for result in results),
        index_entries=0,
        runs=0,
        database_rows=sum(result.database_rows for result in results),
        unfinished=tuple(dict.fromkeys(name for r in results for name in r.unfinished)),
    )


def _record_older_rows(db: sqlite3.Connection, now: str) -> None:
    db.execute(
        "INSERT INTO uploads (kind, owner_id, file_name, content_hash, uploaded_at, accepted)"
        f" SELECT kind, owner_id, '', content_hash, ?, 1 FROM ({_STORED_UPLOADS}) AS stored"
        " WHERE NOT EXISTS (SELECT 1 FROM uploads WHERE accepted AND uploads.kind = stored.kind"
        " AND uploads.owner_id = stored.owner_id)"
        " AND (kind, owner_id) NOT IN (SELECT kind, owner_id FROM unfinished_deletions)",
        (now,),
    )


def _mark_expired(store: Store, now: datetime) -> None:
    now = now.astimezone(UTC)
    cutoff = (now - KEPT_FOR).isoformat()
    with store.writing() as db:
        _record_older_rows(db, now.isoformat())
        due = db.execute(
            "SELECT kind, owner_id FROM uploads GROUP BY kind, owner_id"
            " HAVING COALESCE(MAX(CASE WHEN accepted THEN uploaded_at END), MAX(uploaded_at)) <= ?",
            (cutoff,),
        ).fetchall()
        for kind, owner_id in due:
            _open_deletion(db, kind, owner_id)
            db.execute(
                "UPDATE uploads SET deleting = 1 WHERE kind = ? AND owner_id = ? AND accepted",
                (kind, owner_id),
            )
        db.execute(
            "UPDATE uploads SET deleting = 1 WHERE NOT accepted AND uploaded_at <= ?", (cutoff,)
        )


class _Swept(NamedTuple):
    deleted: int = 0
    failed: int = 0


def _sweep[T](items: Iterable[T], delete: Callable[[T], int]) -> _Swept:
    deleted = failed = 0
    for item in items:
        try:
            deleted += delete(item)
        except FileNotFoundError:
            continue
        except (OSError, sqlite3.Error) as error:
            log.error("an old file could not be deleted: %s", type(error).__name__)
            failed += 1
    return _Swept(deleted, failed)


def _delete_refused_uploads(places: Places) -> _Swept:
    store = places.store

    def delete(upload: Upload) -> int:
        copies = quarantine_stem(upload.owner_id, upload.content_hash)
        scope = _scope(store, upload.kind, [upload], copies)
        _delete_page_images(places, scope)
        _delete_files(places, scope)
        with store.writing() as db:
            return db.execute(
                "DELETE FROM uploads WHERE kind = ? AND owner_id = ? AND file_name = ?"
                " AND content_hash = ? AND deleting",
                upload,
            ).rowcount

    being_deleted = unfinished_deletions(store)
    refused = [u for u in _uploads(store.db, "deleting") if u[:2] not in being_deleted]
    return _sweep(refused, delete)


def _delete_leftovers(places: Places, now: datetime) -> _Swept:
    db, upload_dir = places.store.db, places.upload_dir
    uploads = _uploads(db, "TRUE")
    hashes = {upload.content_hash for upload in uploads}
    hashes |= {content_hash for *_, content_hash in db.execute(_STORED_UPLOADS)}
    copies = tuple(quarantine_stem(u.owner_id, u.content_hash) for u in uploads)

    def has_owner(path: Path) -> bool:
        folder = path.relative_to(upload_dir).parts[0]
        if folder == QUARANTINE_FOLDER:
            return path.name.startswith(copies)
        if folder == PAGE_IMAGE_FOLDER:
            return path.name.split("-page-")[0] in hashes
        return file_hash(path) in hashes

    def delete_if_old(path: Path) -> int:
        found = path.stat()
        age = now.timestamp() - max(found.st_mtime, found.st_ctime)
        if age < KEPT_FOR.total_seconds() or not path.is_file() or has_owner(path):
            return 0
        return _unlink(path)

    unreadable: list[OSError] = []
    found = [
        path
        for path, _ in _plain_uploads(upload_dir, unreadable.append)
        if any(path.suffix.lower() in suffixes for suffixes in _SUFFIXES.values())
    ]
    found += (upload_dir / QUARANTINE_FOLDER).glob("*")
    found += (upload_dir / PAGE_IMAGE_FOLDER).glob("*-page-*.png")
    for error in unreadable:
        _log_unreadable(error)
    swept = _sweep(found, delete_if_old)
    return _Swept(swept.deleted, swept.failed + len(unreadable))


def _delete_late_traces(places: Places) -> _Swept:
    db = places.store.db
    deletions = {
        id_hash: datetime.fromisoformat(deleted_at)
        for id_hash, deleted_at in db.execute("SELECT id_hash, deleted_at FROM deletions")
    }

    def was_deleted(document_id: str, newest: datetime | None) -> bool:
        deleted_at = deletions.get(_id_hash(UploadKind.document, document_id))
        if deleted_at is None or _is_a_filing(db, document_id):
            return False
        if _has_uploads(db, UploadKind.document, document_id) or _exists(
            db, "SELECT 1 FROM documents WHERE document_id = ?", document_id
        ):
            return newest is not None and newest <= deleted_at
        return True

    def delete_if_late(trace: Path) -> int:
        newest = traces.newest_records(trace.read_bytes())
        if not newest or not all(was_deleted(*record) for record in newest.items()):
            return 0
        shutil.rmtree(trace.parent)
        return 1

    return _sweep(places.runs.glob("*/trace.jsonl") if deletions else (), delete_if_late)


def expire_uploads(places: Places, now: datetime) -> ExpiryResult:
    try:
        _tables(places.store)
        _mark_expired(places.store, now)
        due = unfinished_deletions(places.store)
    except sqlite3.Error as error:
        log.error("the daily run could not use the database: %s", type(error).__name__)
        return ExpiryResult(deleted=0, not_finished=1, leftover_files=0)
    statuses = [_finish(places, kind, owner_id).status for kind, owner_id in due]
    swept = []
    for step in (
        lambda: _delete_refused_uploads(places),
        lambda: _delete_leftovers(places, now),
        lambda: _delete_late_traces(places),
    ):
        try:
            swept.append(step())
        except (OSError, sqlite3.Error) as error:
            log.error("a step of the daily run failed: %s", type(error).__name__)
            swept.append(_Swept(failed=1))
    return ExpiryResult(
        deleted=statuses.count("deleted"),
        not_finished=statuses.count("deletion not finished") + sum(s.failed for s in swept),
        leftover_files=sum(s.deleted for s in swept),
    )


def _missing(name: str, setting: str) -> str:
    return f"error: {name} does not exist: set {setting} to its absolute path"


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    database = Path(os.environ.get("TAROT_DB", "data/tarot.db"))
    upload_dir = Path(os.environ.get("TAROT_UPLOAD_DIR", "data/uploads"))
    if not database.is_file():
        raise SystemExit(_missing("the database", "TAROT_DB"))
    if not upload_dir.is_dir():
        raise SystemExit(_missing("the upload folder", "TAROT_UPLOAD_DIR"))
    if not traces.RUNS.is_dir():
        missing = _missing("the runs folder", "TAROT_RUNS_DIR")
        raise SystemExit(f"{missing}, or create the folder if this is a new installation")
    try:
        store = Store(database)
    except sqlite3.Error as error:
        raise SystemExit(f"error: the database cannot be used: {error}") from error
    places = Places(
        store,
        QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333")),
        upload_dir,
        traces.RUNS,
    )
    result = expire_uploads(places, datetime.now(UTC))
    print(result.model_dump_json())
    return 1 if result.not_finished else 0


if __name__ == "__main__":
    sys.exit(main())
