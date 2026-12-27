from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from tarot.schemas import AttributeConflict, Span, Status, TraceRecord
from tarot.traces import append, read

NOW = datetime(2026, 12, 27, 9, 30, tzinfo=UTC)


def record(**overrides):
    fields = {
        "run_id": "run-1",
        "document_id": "doc-1",
        "clause_id": "clause-1",
        "step": "extract",
        "status": Status.ok,
        "input": {"chunk_ids": ["c1", "c2"]},
        "output": {"multiple": 1.5},
        "created_at": NOW,
    }
    return TraceRecord(**(fields | overrides))


def test_conflict_round_trips_with_both_pairs(tmp_path):
    conflict = AttributeConflict(
        attribute="multiple",
        pairs=((1.0, Span(start=0, end=5)), (1.5, Span(start=10, end=15))),
    )
    append(
        record(
            status=Status.conflict_detected,
            output={"conflicts": [conflict.model_dump(mode="json")]},
        ),
        root=tmp_path,
    )

    [stored] = read("run-1", root=tmp_path)

    assert stored.status is Status.conflict_detected
    assert stored.output == {
        "conflicts": [
            {
                "attribute": "multiple",
                "pairs": [[1.0, {"start": 0, "end": 5}], [1.5, {"start": 10, "end": 15}]],
            }
        ]
    }
    assert AttributeConflict.model_validate(stored.output["conflicts"][0]) == conflict


BAD_RUN_IDS = ["../x", "a/b", "", "a" * 65, "Run"]


@pytest.mark.parametrize("run_id", BAD_RUN_IDS)
def test_read_rejects_bad_run_id_even_when_the_file_exists(tmp_path, run_id):
    root = tmp_path / "runs"
    target = root / run_id / "trace.jsonl"
    root.mkdir()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(record().model_dump_json() + "\n")

    with pytest.raises(ValidationError, match="String should match pattern"):
        read(run_id, root=root)


@pytest.mark.parametrize("run_id", BAD_RUN_IDS)
def test_append_rejects_unvalidated_bad_run_id_and_writes_nothing(tmp_path, run_id):
    unvalidated = record().model_copy(update={"run_id": run_id})

    with pytest.raises(ValidationError, match="String should match pattern"):
        append(unvalidated, root=tmp_path / "runs")

    assert list(tmp_path.iterdir()) == []


def test_read_names_an_unknown_run(tmp_path):
    with pytest.raises(FileNotFoundError, match="unknown run_id 'run-9'"):
        read("run-9", root=tmp_path)


GOOD = record().model_dump_json().encode()


@pytest.mark.parametrize(
    ("data", "line"),
    [
        (GOOD + b"\n{not json}\n" + GOOD + b"\n", 2),
        (GOOD + b'\n{"run_id": "run-1"}\n', 2),
        (GOOD + b"\n\n" + GOOD + b"\n", 2),
        (GOOD + b"\n\xff\xfe\n", 2),
        (GOOD + b"\n" + GOOD[:40], 2),
        (GOOD + b"\n" + GOOD, 2),
        (GOOD + b"\n" + GOOD.replace(b'"run-1"', b'"run-2"') + b"\n", 2),
        (b"", 1),
    ],
    ids=[
        "not-json",
        "missing-fields",
        "empty-line",
        "not-utf8",
        "truncated",
        "no-final-newline",
        "other-run",
        "empty-file",
    ],
)
def test_read_reports_the_corrupt_line(tmp_path, data, line):
    append(record(), root=tmp_path)
    (tmp_path / "run-1" / "trace.jsonl").write_bytes(data)

    with pytest.raises(ValueError, match=rf"trace\.jsonl line {line} is corrupt"):
        read("run-1", root=tmp_path)


@pytest.mark.parametrize("field", ["input", "output"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_numbers_are_rejected(field, value):
    with pytest.raises(ValidationError, match="Out of range float values are not JSON compliant"):
        record(**{field: {"payouts": [{"holder": value}]}})


@pytest.mark.parametrize("status", [Status.missing_evidence, Status.needs_review])
def test_failure_states_round_trip(tmp_path, status):
    written = record(status=status, clause_id=None, output={"attempts": 1, "score": None})

    append(written, root=tmp_path)

    assert read("run-1", root=tmp_path) == [written]


def test_records_come_back_in_append_order(tmp_path):
    steps = [record(step="retrieve"), record(step="extract")]
    for step in steps:
        append(step, root=tmp_path)

    assert read("run-1", root=tmp_path) == steps


def test_unicode_line_separator_stays_inside_one_record(tmp_path):
    written = record(output={"text": "a\u2028b\nc"})

    append(written, root=tmp_path)

    assert read("run-1", root=tmp_path) == [written]


def test_runs_do_not_see_each_other(tmp_path):
    longest = "a" * 64
    append(record(output={"n": 1}), root=tmp_path)
    append(record(run_id=longest, output={"n": 2}), root=tmp_path)

    assert [r.output for r in read("run-1", root=tmp_path)] == [{"n": 1}]
    assert [r.output for r in read(longest, root=tmp_path)] == [{"n": 2}]


@pytest.mark.parametrize("run_id", BAD_RUN_IDS)
def test_record_rejects_bad_run_id(run_id):
    with pytest.raises(ValidationError, match="String should match pattern"):
        record(run_id=run_id)


def test_record_rejects_naive_datetime():
    with pytest.raises(ValidationError, match="Input should have timezone info"):
        record(created_at=datetime(2026, 12, 27, 9, 30))


def test_default_root_is_runs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    append(record())

    assert (tmp_path / "runs" / "run-1" / "trace.jsonl").is_file()
    assert read("run-1") == [record()]


def assert_append_writes_nothing(tmp_path, bad, message):
    with pytest.raises(ValueError, match=message):
        append(bad, root=tmp_path / "runs")

    assert list(tmp_path.iterdir()) == []


def test_append_rejects_a_record_too_deep_to_read_back(tmp_path):
    nested = 0
    for _ in range(200):
        nested = [nested]

    assert_append_writes_nothing(tmp_path, record(output={"a": nested}), "recursion limit")


def test_append_rejects_nan_added_after_construction(tmp_path):
    edited = record()
    edited.output["multiple"] = float("nan")

    assert_append_writes_nothing(tmp_path, edited, "Out of range float values")


def test_append_rejects_a_lone_surrogate_without_creating_a_file(tmp_path):
    bad = record(output={"quote": "\ud800"})

    assert_append_writes_nothing(tmp_path, bad, "surrogates not allowed")
