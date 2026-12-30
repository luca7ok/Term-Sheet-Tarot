import csv
import importlib
import io
import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NamedTuple, cast, get_args

from tarot.schemas.forecast import (
    QUANTILE_LEVELS,
    MarketPoint,
    QuantileForecast,
    QuarterForecast,
    Unit,
)
from tarot.schemas.status import RowError

SOURCES = Path("data/market/sources.csv")
GUIDE = "data/market/README.md"
HEADER = ("series_id", "quarter", "value", "unit", "source_url")
MODEL = "mistralai/Timestral-209M"
MODEL_REVISION = "9874d252ab0aae16f7f7c999f98f98d6ad7d8365"
QUARTERS_PER_YEAR = 4
MAX_HORIZON = 40
MAX_PERCENT = 100

Forecaster = Callable[[Sequence[float], int], list[list[float]]]

_FORMATS = {
    "series_id": (re.compile(r"[a-z0-9_]+"), "use lowercase letters, digits and underscores"),
    "quarter": (re.compile(r"\d{4}-Q[1-4]", re.ASCII), "write the quarter as 2025-Q3"),
    "value": (re.compile(r"\d+(\.\d+)?", re.ASCII), "write a plain decimal, such as 17.5"),
    "source_url": (re.compile(r"https://[^\s/]+\S*"), "give an https:// link to the report"),
}


class MarketDataError(ValueError):
    def __init__(self, path: Path, errors: Sequence[RowError]) -> None:
        self.errors = tuple(errors)
        listed = "; ".join(f"row {e.row}, {e.column}: {e.message}" for e in errors)
        super().__init__(f"{path} was rejected: {listed}")


class Series(NamedTuple):
    unit: Unit
    points: tuple[MarketPoint, ...]


def _index(quarter: str) -> int:
    return int(quarter[:4]) * QUARTERS_PER_YEAR + int(quarter[-1]) - 1


def _quarter(index: int) -> str:
    return f"{index // QUARTERS_PER_YEAR:04d}-Q{index % QUARTERS_PER_YEAR + 1}"


def _cell_errors(row: int, cells: dict[str, str]) -> list[RowError]:
    errors = [
        RowError(row=row, column=name, message=f"{cells[name]!r}: {rule}")
        for name, (pattern, rule) in _FORMATS.items()
        if not pattern.fullmatch(cells[name])
    ]
    number = _FORMATS["value"][0].fullmatch(cells["value"])
    if number and not math.isfinite(float(number[0])):
        errors.append(RowError(row=row, column="value", message="this number is too large"))
    elif number and cells["unit"] == "percent" and float(number[0]) > MAX_PERCENT:
        message = (
            f"{cells['value']!r}: a percent cannot be above 100, so check the value and the unit"
        )
        errors.append(RowError(row=row, column="value", message=message))
    if cells["unit"] not in get_args(Unit):
        message = f"{cells['unit']!r}: use {' or '.join(get_args(Unit))}"
        errors.append(RowError(row=row, column="unit", message=message))
    return errors


def _series_errors(rows: list[tuple[int, dict[str, str]]]) -> list[RowError]:
    errors = []
    if len(rows) < QUARTERS_PER_YEAR:
        for row, cells in rows:
            message = (
                f"{cells['series_id']!r} has {len(rows)} of the {QUARTERS_PER_YEAR} quarters"
                " a series needs, so check the spelling or add the others"
            )
            errors.append(RowError(row=row, column="series_id", message=message))
    units = Counter(cells["unit"] for _, cells in rows).most_common()
    unit, most = units[0]
    tied = len(units) > 1 and units[1][1] == most
    for row, cells in rows:
        if tied:
            message = f"{cells['unit']!r}: this series uses two units equally often, but needs one"
            errors.append(RowError(row=row, column="unit", message=message))
        elif cells["unit"] != unit:
            message = f"{cells['unit']!r}: this series already uses {unit!r}"
            errors.append(RowError(row=row, column="unit", message=message))
    ordered = sorted(rows, key=lambda item: (_index(item[1]["quarter"]), item[0]))
    for (_, before), (row, cells) in zip(ordered, ordered[1:], strict=False):
        step = _index(cells["quarter"]) - _index(before["quarter"])
        if step == 0:
            message = f"{cells['quarter']} appears twice in this series"
            errors.append(RowError(row=row, column="quarter", message=message))
        elif step > 1:
            gap = _quarter(_index(before["quarter"]) + 1)
            message = f"{gap} is missing before {cells['quarter']}"
            errors.append(RowError(row=row, column="quarter", message=message))
    return errors


def load_market_series(path: Path) -> dict[str, Series]:
    if not path.is_file():
        raise FileNotFoundError(f"{path} does not exist: see {GUIDE} for how to create it")

    def refuse(column: str, message: str, row: int = 1) -> MarketDataError:
        return MarketDataError(path, [RowError(row=row, column=column, message=message)])

    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as error:
        raise refuse("file", "the file is not UTF-8") from error
    if text.startswith("\ufeff"):
        message = (
            "the file starts with a byte order mark (BOM): save it as UTF-8 without a BOM,"
            " not as 'CSV UTF-8' in Excel"
        )
        raise refuse("header", message)
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    rows: list[tuple[int, list[str]]] = []
    start = 1
    try:
        for record in reader:
            rows.append((start, record))
            start = reader.line_num + 1
    except csv.Error as error:
        raise refuse("file", f"not valid CSV: {error}", start) from error
    if not rows or tuple(rows[0][1]) != HEADER:
        raise refuse("header", f"the first row must be {','.join(HEADER)}")
    if len(rows) == 1:
        raise refuse("file", "there is no data under the header")

    errors: list[RowError] = []
    by_series: dict[str, list[tuple[int, dict[str, str]]]] = {}
    for row, record in rows[1:]:
        if len(record) != len(HEADER):
            message = f"expected {len(HEADER)} cells, found {len(record)}"
            errors.append(RowError(row=row, column="row", message=message))
            continue
        cells = dict(zip(HEADER, record, strict=True))
        if found := _cell_errors(row, cells):
            errors += found
        else:
            by_series.setdefault(cells["series_id"], []).append((row, cells))
    if not errors:
        errors = [error for series in by_series.values() for error in _series_errors(series)]
    if errors:
        raise MarketDataError(path, sorted(errors, key=lambda error: error.row))
    return {
        series_id: Series(
            cast(Unit, series[0][1]["unit"]),
            tuple(
                MarketPoint(
                    quarter=cells["quarter"],
                    value=float(cells["value"]),
                    source_url=cells["source_url"],
                )
                for _, cells in sorted(series, key=lambda item: _index(item[1]["quarter"]))
            ),
        )
        for series_id, series in by_series.items()
    }


def predict(
    forecaster: Forecaster, values: Sequence[float], horizon: int, steps: str
) -> list[list[float]]:
    predicted = forecaster(values, horizon)
    if len(predicted) != horizon:
        raise ValueError(f"the model returned {len(predicted)} {steps} instead of {horizon}")
    return predicted


def seasonal_naive(values: Sequence[float], horizon: int) -> list[float]:
    if len(values) < QUARTERS_PER_YEAR:
        raise ValueError(f"a forecast needs at least {QUARTERS_PER_YEAR} quarters")
    last_year = values[-QUARTERS_PER_YEAR:]
    return [last_year[step % QUARTERS_PER_YEAR] for step in range(horizon)]


def timestral_forecaster() -> Forecaster:
    local = Path(MODEL).absolute()
    if local.exists():
        raise RuntimeError(f"{local} would replace the pinned model: move or rename it")
    forecaster = importlib.import_module("timestral").TimestralForecaster
    numpy = importlib.import_module("numpy")
    model = forecaster.from_pretrained(MODEL, device="cpu", revision=MODEL_REVISION)
    if tuple(model.quantile_levels) != QUANTILE_LEVELS:
        raise RuntimeError(f"{MODEL} gives other quantile levels than expected")

    def forecast(values: Sequence[float], horizon: int) -> list[list[float]]:
        context = numpy.asarray(values, dtype="float32")
        result: list[list[float]] = model.forecast(context, horizon).quantiles[0, 0].tolist()
        return result

    return forecast


def forecast_market(
    series_id: str, horizon: int, forecaster: Forecaster, path: Path = SOURCES
) -> QuantileForecast | None:
    if not 1 <= horizon <= MAX_HORIZON:
        raise ValueError(f"horizon must be from 1 to {MAX_HORIZON} quarters")
    series = load_market_series(path).get(series_id)
    if series is None:
        return None
    values = [point.value for point in series.points]
    baseline = seasonal_naive(values, horizon)
    predicted = predict(forecaster, values, horizon, "quarters")
    last = _index(series.points[-1].quarter)
    return QuantileForecast(
        series_id=series_id,
        unit=series.unit,
        history=series.points,
        quarters=tuple(
            QuarterForecast(
                quarter=_quarter(last + step), quantiles=tuple(quantiles), seasonal_naive=naive
            )
            for step, (quantiles, naive) in enumerate(zip(predicted, baseline, strict=True), 1)
        ),
        model=MODEL,
        model_revision=MODEL_REVISION,
    )
