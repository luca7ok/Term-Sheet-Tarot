import contextlib
import csv
import importlib
import io
import re
import zipfile
import zlib
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from itertools import chain, product
from typing import Any, NamedTuple
from xml.parsers import expat

from pydantic import ValidationError

from tarot.ingest.parse import Store
from tarot.schemas.base import sha256_hex
from tarot.schemas.company import (
    CapTable,
    CapTableRow,
    KpiMonth,
    KpiSeries,
    class_terms,
    month_index,
)
from tarot.schemas.status import RowError

SUFFIXES = (".csv", ".xlsx")
MAX_FILE_BYTES = 5_000_000
MAX_UNPACKED_BYTES = 30_000_000
MAX_ROWS = 5000
MAX_COLUMNS = 50
MAX_SHEETS = 20
MAX_ELEMENTS = 2_000_000
MAX_DETAILS = 100_000
NONE = "none"

_CHUNK_BYTES = 65_536
_LAST_SHEET_ROW = 1_048_576
_SHEET_NAMESPACE = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_CELL_TAGS = frozenset({"row", "c", "v", "f", "is", "t"})
_MOST_CHILDREN = {"row": MAX_COLUMNS + 1, "c": 8, "v": 0, "f": 0, "t": 0, "is": 1000, "si": 1000}
_UNREADABLE = "the file is not a readable XLSX workbook"
_TOO_MANY_CELLS = f"use at most {MAX_ROWS} rows and {MAX_COLUMNS} columns"


class CompanyDataKind(StrEnum):
    cap_table = "cap_table"
    kpi = "kpi"


COLUMNS: dict[CompanyDataKind, tuple[str, ...]] = {
    CompanyDataKind.cap_table: tuple(CapTableRow.model_fields),
    CompanyDataKind.kpi: tuple(KpiMonth.model_fields),
}
_ALIASES = {
    "shareholder": "holder",
    "stockholder": "holder",
    "investor": "holder",
    "name": "holder",
    "class": "share_class",
    "series": "share_class",
    "security": "share_class",
    "number_of_shares": "shares",
    "share_count": "shares",
    "amount_invested": "invested",
    "investment": "invested",
    "multiple": "liquidation_multiple",
    "liquidation_preference": "liquidation_multiple",
    "participation": "participating",
    "cap": "participation_cap_multiple",
    "participation_cap": "participation_cap_multiple",
    "rank": "seniority_rank",
    "seniority": "seniority_rank",
    "date": "month",
    "period": "month",
    "sales": "revenue",
    "burn_rate": "burn",
    "net_burn": "burn",
    "cash_balance": "cash",
    "ending_cash": "cash",
}


class CompanyDataRejected(ValueError):
    def __init__(
        self, errors: Sequence[RowError], suggested_mapping: Mapping[str, str] | None = None
    ) -> None:
        self.errors = tuple(sorted(errors, key=lambda error: error.row))
        self.suggested_mapping = dict(suggested_mapping or {})
        super().__init__("; ".join(f"row {e.row}, {e.column}: {e.message}" for e in self.errors))


class MappingRejected(ValueError):
    pass


class _Unreadable(NamedTuple):
    reason: str


Cell = str | _Unreadable
Grid = list[list[Cell]]


def _file_error(message: str, row: int = 1) -> CompanyDataRejected:
    return CompanyDataRejected([RowError(row=row, column="file", message=message)])


def _line_break_error(grid: Grid, record: Sequence[str]) -> CompanyDataRejected:
    message = "a cell holds a line break"
    if not grid:
        return _file_error(message)
    header = grid[0]
    errors = []
    for at, cell in enumerate(record):
        if "\n" in cell or "\r" in cell:
            name = str(header[at]).strip() if at < len(header) else ""
            column = _short(name) if name else _column_place(at + 1)
            errors.append(RowError(row=len(grid) + 1, column=column, message=message))
    return CompanyDataRejected(errors)


def _read_csv(data: bytes) -> Grid:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise _file_error("the file is not UTF-8: save it as CSV UTF-8") from error
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    grid: Grid = []
    try:
        for record in reader:
            if reader.line_num != len(grid) + 1:
                raise _line_break_error(grid, record)
            grid.append(list(record))
    except csv.Error as error:
        raise _file_error(f"not valid CSV: {error}", len(grid) + 1) from error
    return grid


def _cell_text(value: object, kind: str, is_formula: bool) -> Cell:
    if value is None:
        return _Unreadable("the formula has no stored value") if is_formula else ""
    if kind == "e":
        return _Unreadable(f"the cell holds the error {value}")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        text = f"{Decimal(repr(value)):f}"
        return text.removesuffix(".0")
    if isinstance(value, date | time | timedelta):
        return _Unreadable("the cell is a date: format the column as text and type it again")
    return str(value)


class _WorkbookScan:
    def __init__(self) -> None:
        self.merged: dict[str, list[str]] = {}
        self.formulas: dict[str, set[tuple[int, int]]] = {}
        self._place = importlib.import_module("openpyxl.utils").coordinate_to_tuple
        self._elements = 0
        self._details = 0
        self._sheets = 0
        self._row = 0
        self._column = 0
        self._part = ""
        self._room = [MAX_ELEMENTS]

    def read(self, archive: zipfile.ZipFile) -> None:
        parts = archive.infolist()
        if sum(part.file_size for part in parts) > MAX_UNPACKED_BYTES:
            raise _file_error("the workbook is too large")
        for part in parts:
            if part.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise _file_error(_UNREADABLE)
            self._part = part.filename
            self.merged[self._part], self.formulas[self._part] = [], set()
            self._row = self._column = 0
            self._room = [MAX_ELEMENTS]
            parser = expat.ParserCreate(namespace_separator=" ")
            parser.StartElementHandler = self._start
            parser.EndElementHandler = self._end
            parser.StartDoctypeDeclHandler = self._doctype
            read = 0
            with archive.open(part) as content, contextlib.suppress(expat.ExpatError):
                while chunk := content.read(_CHUNK_BYTES):
                    parser.Parse(chunk, False)
                    read += len(chunk)
                    if read - parser.CurrentByteIndex > _CHUNK_BYTES:
                        raise _file_error("the workbook is too large")

    def _doctype(self, *_: object) -> None:
        raise _file_error(_UNREADABLE)

    def _end(self, _: str) -> None:
        self._room.pop()

    def _start(self, name: str, attributes: dict[str, str]) -> None:
        namespace, _, tag = name.rpartition(" ")
        if namespace != _SHEET_NAMESPACE:
            tag = ""
        self._elements += 1 + len(attributes)
        self._details += tag not in _CELL_TAGS
        self._sheets += tag == "sheet"
        self._room[-1] -= 1
        if self._elements > MAX_ELEMENTS or self._details > MAX_DETAILS or self._room[-1] < 0:
            raise _file_error("the workbook is too large")
        if self._sheets > MAX_SHEETS:
            raise _file_error(f"the workbook has more than {MAX_SHEETS} sheets: keep only one")
        self._room.append(_MOST_CHILDREN.get(tag, MAX_ELEMENTS))
        if tag == "sheetData":
            self._row = 0
        elif tag == "row":
            self._start_row(attributes)
        elif tag == "c" and self._row:
            self._start_cell(attributes)
        elif tag == "f" and self._row:
            self.formulas[self._part].add((self._row, self._column))
        elif tag == "mergeCell":
            self.merged[self._part].append(attributes["ref"])

    def _start_row(self, attributes: dict[str, str]) -> None:
        row = int(attributes.get("r", self._row + 1))
        if not self._row < row <= _LAST_SHEET_ROW:
            raise _file_error(_UNREADABLE)
        self._row, self._column = row, 0

    def _start_cell(self, attributes: dict[str, str]) -> None:
        row, column = self._row, self._column + 1
        if "r" in attributes:
            row, column = self._place(attributes["r"])
        if row != self._row or column <= self._column:
            raise _file_error(_UNREADABLE)
        if row > MAX_ROWS + 1 or column > MAX_COLUMNS:
            raise _file_error(_TOO_MANY_CELLS)
        self._column = column


def _blank_merged(grid: Grid, ranges: Sequence[str]) -> None:
    boundaries = importlib.import_module("openpyxl.utils").range_boundaries
    area = 0
    for merged in ranges:
        left, top, right, bottom = boundaries(merged)
        rows = range(top, min(bottom, len(grid)) + 1)
        columns = range(left, min(right, MAX_COLUMNS) + 1)
        area += len(rows) * len(columns)
        if area > (MAX_ROWS + 1) * MAX_COLUMNS:
            raise _file_error(_UNREADABLE)
        for row, column in product(rows, columns):
            if (row, column) != (top, left):
                grid[row - 1][column - 1] = ""


def _has_known_style(cell: Any) -> bool:
    try:
        return cell.value is None or cell.style_array is not None
    except IndexError:
        return False


def _sheet_grid(sheet: Any, formulas: Collection[tuple[int, int]]) -> Grid:
    rows = list(sheet.iter_rows(max_row=MAX_ROWS + 1, max_col=MAX_COLUMNS))
    if not all(map(_has_known_style, chain(*rows))):
        raise _file_error(_UNREADABLE)
    return [
        [
            _cell_text(cell.value, cell.data_type, (row, column) in formulas)
            for column, cell in enumerate(cells, 1)
        ]
        for row, cells in enumerate(rows, 1)
    ]


def _workbook_grid(data: bytes) -> Grid:
    scan = _WorkbookScan()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        scan.read(archive)
    load_workbook = importlib.import_module("openpyxl").load_workbook
    book = load_workbook(io.BytesIO(data), read_only=True, keep_links=False, data_only=True)
    used: list[Grid] = []
    for sheet in book.worksheets:
        part = sheet._worksheet_path
        grid = _sheet_grid(sheet, scan.formulas[part])
        if any(cell != "" for row in grid for cell in row):
            _blank_merged(grid, scan.merged[part])
            while grid[0] and _is_blank(grid[0][-1]):
                grid[0].pop()
            used.append(grid)
    if len(used) > 1:
        raise _file_error(f"the workbook has {len(used)} sheets with data: keep only one")
    letters = sum(len(cell) for row in chain(*used) for cell in row if isinstance(cell, str))
    if letters > MAX_FILE_BYTES:
        raise _file_error("the workbook is too large")
    return used[0] if used else []


def _read_xlsx(data: bytes) -> Grid:
    try:
        return _workbook_grid(data)
    except CompanyDataRejected:
        raise
    except (
        zipfile.BadZipFile,
        zlib.error,
        LookupError,
        TypeError,
        ValueError,
        SyntaxError,
        OSError,
        EOFError,
        RuntimeError,
    ) as error:
        raise _file_error(_UNREADABLE) from error


def _column_place(number: int) -> str:
    letter = importlib.import_module("openpyxl.utils").get_column_letter(number)
    return f"column {letter}"


def _is_blank(cell: Cell) -> bool:
    return isinstance(cell, str) and not cell.strip()


def _trimmed(grid: Grid) -> Grid:
    width = max(
        (at + 1 for row in grid for at, cell in enumerate(row) if not _is_blank(cell)), default=0
    )
    rows = [row[:width] for row in grid]
    while rows and all(map(_is_blank, rows[-1])):
        rows.pop()
    return rows


def read_grid(data: bytes, suffix: str) -> Grid:
    if len(data) > MAX_FILE_BYTES:
        raise _file_error("the file is too large")
    grid = _trimmed(_read_csv(data) if suffix.lower() == ".csv" else _read_xlsx(data))
    if not grid:
        raise _file_error("the file is empty")
    if len(grid) > MAX_ROWS + 1 or max(map(len, grid)) > MAX_COLUMNS:
        raise _file_error(_TOO_MANY_CELLS)
    return grid


def grid_text(grid: Grid) -> str:
    return "\n".join(
        " ".join(cell if isinstance(cell, str) else cell.reason for cell in row) for row in grid
    )


def _suggest(missing: Sequence[str], unknown: Sequence[str]) -> dict[str, str]:
    left = list(missing)
    suggested: dict[str, str] = {}
    for column in unknown:
        plain = re.sub(r"[^a-z0-9]+", "_", column.lower()).strip("_")
        wanted = plain if plain in left else _ALIASES.get(plain)
        if wanted in left:
            suggested[column] = wanted
            left.remove(wanted)
    return suggested


def _columns(
    header: Sequence[Cell], kind: CompanyDataKind, mapping: Mapping[str, str]
) -> tuple[list[str | None], list[RowError], dict[str, str]]:
    wanted = COLUMNS[kind]
    names = [cell if isinstance(cell, str) else "" for cell in header]
    for source, target in mapping.items():
        if source not in names:
            raise MappingRejected(f"the file has no column {source!r}")
        if target not in wanted:
            raise MappingRejected(f"{target!r} is not one of {', '.join(wanted)}")
    mapped = [mapping.get(name, name) for name in names]
    for target in mapping.values():
        if mapped.count(target) > 1:
            raise MappingRejected(f"two columns would become {target!r}")
    for source in mapping:
        if source in wanted:
            raise MappingRejected(f"{source!r} already has a template name")
    errors: list[RowError] = []
    unknown: list[str] = []
    columns: list[str | None] = []
    for at, name in enumerate(mapped):
        known = name in wanted and name not in columns
        columns.append(name if known else None)
        if not name.strip():
            place = _column_place(at + 1)
            errors.append(RowError(row=1, column=place, message="the column has no name"))
        elif name in wanted and not known:
            errors.append(RowError(row=1, column=name, message="the column appears twice"))
        elif not known:
            unknown.append(name)
            errors.append(RowError(row=1, column=_short(name), message="unknown column"))
    missing = [name for name in wanted if name not in columns]
    errors += [RowError(row=1, column=name, message="missing column") for name in missing]
    return columns, errors, _suggest(missing, unknown)


def _short(text: str) -> str:
    return text if len(text) <= 40 else f"{text[:37]}..."


def _number(text: str) -> Decimal:
    if not re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", text):
        raise ValueError("write a plain number, such as 1250000.50")
    return Decimal(text)


def _whole(text: str) -> int:
    if not re.fullmatch(r"-?(0|[1-9][0-9]{0,17})", text):
        raise ValueError("write a whole number, such as 1000000")
    return int(text)


def _flag(text: str) -> bool:
    if text not in ("true", "false", "TRUE", "FALSE"):
        raise ValueError("write true or false")
    return text.lower() == "true"


def _month(text: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", text):
        raise ValueError("write the month as 2025-01")
    return text


def _optional(read: Callable[[str], object]) -> Callable[[str], object]:
    def reader(text: str) -> object:
        if text == NONE:
            return None
        try:
            return read(text)
        except ValueError as error:
            raise ValueError(f"{error}, or {NONE}") from error

    return reader


_READERS: dict[str, Callable[[str], object]] = {
    "holder": str,
    "share_class": str,
    "shares": _whole,
    "invested": _number,
    "liquidation_multiple": _optional(_number),
    "participating": _optional(_flag),
    "participation_cap_multiple": _optional(_number),
    "seniority_rank": _optional(_whole),
    "month": _month,
    "revenue": _number,
    "burn": _number,
    "cash": _number,
}


def _row_values(
    row: int, cells: Sequence[Cell], columns: Sequence[str | None]
) -> tuple[dict[str, object], list[RowError]]:
    values: dict[str, object] = {}
    errors: list[RowError] = []
    for at, column in enumerate(columns):
        if column is None:
            continue
        cell = cells[at] if at < len(cells) else ""
        if isinstance(cell, _Unreadable):
            errors.append(RowError(row=row, column=column, message=cell.reason))
        elif _is_blank(cell):
            hint = f": write {NONE} if there is none" if column in _CAN_BE_NONE else ""
            errors.append(RowError(row=row, column=column, message=f"the cell is empty{hint}"))
        else:
            try:
                values[column] = _READERS[column](cell)
            except ValueError as error:
                message = f"{_short(cell)!r}: {error}"
                errors.append(RowError(row=row, column=column, message=message))
    for at, extra in enumerate(cells[len(columns) :], len(columns) + 1):
        if not _is_blank(extra):
            place = _column_place(at)
            errors.append(RowError(row=row, column=place, message="the cell is outside the table"))
    return values, errors


def _field_errors(
    row: int, values: dict[str, object], model: type[CapTableRow] | type[KpiMonth]
) -> list[RowError]:
    try:
        model.model_validate(values)
    except ValidationError as error:
        return [
            RowError(row=row, column=str(item["loc"][0]), message=item["msg"])
            for item in error.errors()
            if item["loc"] and item["loc"][0] in values
        ]
    return []


def _preference_errors(row: int, values: dict[str, object]) -> list[RowError]:
    if not values.keys() >= _CAN_BE_NONE:
        return []
    parts = ("liquidation_multiple", "participating", "seniority_rank")
    empty = [name for name in parts if values[name] is None]
    if 0 < len(empty) < len(parts):
        message = f"{NONE}, but the row states other terms of a preference"
        return [RowError(row=row, column=name, message=message) for name in empty]
    column = "participation_cap_multiple"
    cap, multiple = values[column], values["liquidation_multiple"]
    if cap is None:
        return []
    if not values["participating"]:
        message = f"only participating shares can have a cap: write {NONE}"
        return [RowError(row=row, column=column, message=message)]
    if isinstance(cap, Decimal) and isinstance(multiple, Decimal) and cap < multiple:
        message = "the cap is below the liquidation multiple"
        return [RowError(row=row, column=column, message=message)]
    return []


def _class_errors(rows: Sequence[tuple[int, CapTableRow]]) -> list[RowError]:
    first: dict[str, tuple[int, CapTableRow]] = {}
    errors: list[RowError] = []
    for number, row in rows:
        name = row.share_class.strip().casefold()
        first_number, same_class = first.setdefault(name, (number, row))
        if row.share_class != same_class.share_class:
            message = f"row {first_number} writes this class as {_short(same_class.share_class)!r}"
            errors.append(RowError(row=number, column="share_class", message=message))
        errors += [
            RowError(row=number, column=column, message=f"row {first_number} has another value")
            for column, value, wanted in zip(
                _TERMS, class_terms(row), class_terms(same_class), strict=True
            )
            if value != wanted
        ]
    return errors


def _month_errors(months: Sequence[tuple[int, str | None]]) -> list[RowError]:
    seen: dict[int, int] = {}
    errors: list[RowError] = []
    before: str | None = None
    for row, month in months:
        if month is None:
            before = None
            continue
        index = month_index(month)
        start = month_index(before) if before is not None else index
        missing = next((at for at in range(start + 1, index) if at not in seen), None)
        message = None
        if index in seen:
            message = f"{month} is already in row {seen[index]}"
        elif index < start:
            message = f"{month} is out of order after {before}"
        elif missing is not None:
            message = f"{missing // 12:04d}-{missing % 12 + 1:02d} is missing before {month}"
        if message:
            errors.append(RowError(row=row, column="month", message=message))
        if index not in seen:
            seen[index] = row
            before = month
    return errors


def parse_company_data(
    grid: Grid, kind: CompanyDataKind, company_id: str, mapping: Mapping[str, str] | None = None
) -> CapTable | KpiSeries:
    columns, errors, suggested = _columns(grid[0], kind, mapping or {})
    model = CapTableRow if kind is CompanyDataKind.cap_table else KpiMonth
    rows: list[tuple[int, dict[str, object]]] = []
    for number, cells in enumerate(grid[1:], 2):
        if all(map(_is_blank, cells)):
            errors.append(RowError(row=number, column="row", message="the row is empty"))
            continue
        values, unread = _row_values(number, cells, columns)
        errors += unread + _field_errors(number, values, model)
        if model is CapTableRow:
            errors += _preference_errors(number, values)
        rows.append((number, values))
    if kind is CompanyDataKind.kpi:
        months = [(row, str(v["month"]) if "month" in v else None) for row, v in rows]
        errors += _month_errors(months)
        if errors:
            raise CompanyDataRejected(errors, suggested)
        kpis = tuple(KpiMonth.model_validate(values) for _, values in rows)
        return KpiSeries(company_id=company_id, months=kpis)
    if not grid[1:]:
        errors.append(RowError(row=2, column="holder", message="the table has no holders"))
    if errors:
        raise CompanyDataRejected(errors, suggested)
    holders = [(number, CapTableRow.model_validate(values)) for number, values in rows]
    if errors := _class_errors(holders):
        raise CompanyDataRejected(errors)
    return CapTable(company_id=company_id, rows=tuple(row for _, row in holders))


_TERMS = (
    "liquidation_multiple",
    "participating",
    "participation_cap_multiple",
    "seniority_rank",
)
_CAN_BE_NONE = frozenset(_TERMS)

_TABLE = (
    "CREATE TABLE IF NOT EXISTS company_data (company_id TEXT, kind TEXT, data_json TEXT,"
    " file_name TEXT, content_hash TEXT, loaded_at TEXT, PRIMARY KEY (company_id, kind))"
)


def put_company_data(
    store: Store, data: CapTable | KpiSeries, *, file_name: str, content: bytes
) -> None:
    if isinstance(data, KpiSeries) and not data.months:
        stored = get_kpi_series(store, data.company_id)
        if stored and stored.months:
            message = f"the sheet has no months: the {len(stored.months)} stored months were kept"
            raise CompanyDataRejected([RowError(row=2, column="month", message=message)])
    kind = CompanyDataKind.cap_table if isinstance(data, CapTable) else CompanyDataKind.kpi
    with store.db:
        store.db.execute(_TABLE)
        store.db.execute(
            "INSERT OR REPLACE INTO company_data VALUES (?, ?, ?, ?, ?, ?)",
            (
                data.company_id,
                kind,
                data.model_dump_json(),
                file_name,
                sha256_hex(content),
                datetime.now(UTC).isoformat(),
            ),
        )


def _stored(store: Store, company_id: str, kind: CompanyDataKind) -> str | None:
    with store.db:
        store.db.execute(_TABLE)
    row = store.db.execute(
        "SELECT data_json FROM company_data WHERE company_id = ? AND kind = ?", (company_id, kind)
    ).fetchone()
    return None if row is None else str(row[0])


def get_cap_table(store: Store, company_id: str) -> CapTable | None:
    data = _stored(store, company_id, CompanyDataKind.cap_table)
    return None if data is None else CapTable.model_validate_json(data)


def get_kpi_series(store: Store, company_id: str) -> KpiSeries | None:
    data = _stored(store, company_id, CompanyDataKind.kpi)
    return None if data is None else KpiSeries.model_validate_json(data)
