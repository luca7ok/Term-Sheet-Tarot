import json
import runpy
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from qdrant_client import QdrantClient

from eval import run
from eval.run import case_ids_hash, filing_bootstrap
from tarot.ingest.chunk import chunk
from tarot.ingest.index import index_chunks
from tarot.ingest.parse import parse_file
from tarot.retrieval.evaluate import evaluate, score_questions
from tarot.schemas import ChunkingVariant, DocumentSource
from tarot.schemas.eval_result import EvalResult, MetricResult

ANALYZE = Path(__file__).parents[1] / "experiments" / "e1" / "analyze.py"


def test_case_ids_hash_ignores_order_and_sees_a_changed_id():
    # printf 'a\nb' | shasum -a 256
    expected = "sha256:7e18f737311b2dc3b2f269dd78396b0351f14fb66efa879f768cb23181883c78"
    assert case_ids_hash(["a", "b"]) == case_ids_hash(["b", "a"]) == expected
    assert case_ids_hash(["a", "c"]) != expected


def test_bootstrap_resamples_filings_not_questions():
    docs = ["a"] * 100 + ["b"] * 100
    assert filing_bootstrap(docs, [1.0] * 100 + [0.0] * 100) == (0.0, 1.0)


def test_bootstrap_matches_the_e1_analysis_script():
    # many filings and irrational steps, so neighbouring resample means differ
    docs = [f"d{i % 17}" for i in range(60)]
    diff = [i**0.5 % 1 - 0.4 for i in range(60)]
    e1 = runpy.run_path(str(ANALYZE))["filing_bootstrap"]
    assert filing_bootstrap(docs, diff) == e1([{"document_id": d} for d in docs], diff)


def test_bootstrap_rejects_scores_that_do_not_line_up_with_filings():
    with pytest.raises(ValueError, match="argument 2 is longer"):
        filing_bootstrap(["a"], [1.0, 0.0])


METRIC = {"name": "m", "baseline": 0.25, "proposed": 0.75, "delta": 0.5, "ci_95": (0.5, 0.5)}
RESULT = {
    "exp_id": "E1",
    "dataset_version": "v",
    "corpus_snapshot": "s",
    "case_ids_hash": "sha256:" + "0" * 64,
    "n_cases": 1,
    "metrics": [METRIC],
}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"delta": 0.4}, "delta must equal proposed - baseline"),
        ({"ci_95": (0.6, 0.5)}, "lower bound is above the upper bound"),
        ({"baseline": float("nan")}, "finite number"),
    ],
)
def test_metric_result_rejects_inconsistent_numbers(change, message):
    with pytest.raises(ValidationError, match=message):
        MetricResult(**(METRIC | change))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"n_cases": 0}, "greater than or equal to 1"),
        ({"metrics": []}, "at least 1 item"),
        ({"case_ids_hash": "abc"}, "should match pattern"),
        ({"split": "dev"}, "Extra inputs are not permitted"),
    ],
)
def test_eval_result_rejects_bad_fields(change, message):
    assert EvalResult(**RESULT)
    with pytest.raises(ValidationError, match=message):
        EvalResult(**(RESULT | change))


TEXT = (
    "ARTICLE IV\nSection 4.1 Liquidation. The holders receive the preference.\n\n"
    "Section 4.2 Voting. Each share has one vote on every matter.\n"
)


def embed(texts):
    return [[1.0, 0.0] if "vot" in t.lower() else [0.0, 1.0] for t in texts]


def build_index(tmp_path: Path) -> list[dict]:
    """Index one filing as C0 (one chunk) and C2 (one per section); return two questions."""
    (tmp_path / "d.txt").write_text(TEXT)
    parsed = parse_file(tmp_path / "d.txt", "d", DocumentSource.UPLOAD)
    qdrant = QdrantClient(path=str(tmp_path / "qdrant"))
    spans = {}
    for variant in (ChunkingVariant.C0, ChunkingVariant.C2):
        chunks = chunk(parsed, variant, lambda t: len(t.split()))
        index_chunks(qdrant, chunks, embed, {})
        spans |= {c.section_path[-1]: c.span for c in chunks if c.section_path}
    qdrant.close()
    return [
        {
            "id": name,
            "document_id": "d",
            "question": "How do shares vote?",
            "dataset_version": "v1",
            "corpus_snapshot": "s1",
            "supporting_spans": [{"start": spans[title].start, "end": spans[title].end}],
        }
        for name, title in (("q1", "Section 4.2 Voting."), ("q2", "Section 4.1 Liquidation."))
    ]


def test_score_questions_returns_scores_in_row_order(tmp_path):
    rows = build_index(tmp_path)
    qdrant = QdrantClient(path=str(tmp_path / "qdrant"))
    summary, per_question = score_questions(qdrant, embed, rows, ChunkingVariant.C2, 1)
    assert per_question == {"recall@1": [1.0, 0.0], "ndcg@1": [1.0, 0.0]}
    assert summary["recall@1"] == summary["ndcg@1"] == 0.5
    assert summary == evaluate(qdrant, embed, rows, ChunkingVariant.C2, 1)
    qdrant.close()


def setup_g2(tmp_path: Path, monkeypatch, rows: list[dict], test_documents: str = "") -> None:
    (tmp_path / "generated.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (tmp_path / "test_documents.txt").write_text(test_documents)
    monkeypatch.setattr(run, "G2", tmp_path)
    monkeypatch.setattr(run, "qwen_embedder", lambda: embed)
    source = tmp_path / "d.txt"
    monkeypatch.setattr(run, "parsed_g1", lambda: [parse_file(source, "d", DocumentSource.UPLOAD)])
    monkeypatch.setattr(run, "qwen_token_counter", lambda: lambda t: len(t.split()))


def argv(tmp_path: Path, baseline="c0", proposed="c2", **change: str) -> list[str]:
    for variant in ("c0", "c2"):
        (tmp_path / f"{variant}.yaml").write_text(
            f"variant: {variant}\nk: 1\nqdrant_path: {tmp_path / 'qdrant'}\n"
        )
    args = {
        "exp-id": "E1",
        "dataset-version": "v1",
        "corpus-snapshot": "s1",
        "baseline": str(tmp_path / f"{baseline}.yaml"),
        "proposed": str(tmp_path / f"{proposed}.yaml"),
        "out": str(tmp_path / "out" / "results.json"),
    } | {key.replace("_", "-"): value for key, value in change.items()}
    return [part for key, value in args.items() for part in (f"--{key}", value)]


def test_run_writes_the_result_schema(tmp_path, monkeypatch):
    setup_g2(tmp_path, monkeypatch, build_index(tmp_path))
    run.main(argv(tmp_path))
    halved = {"baseline": 1.0, "proposed": 0.5, "delta": -0.5, "ci_95": [-0.5, -0.5]}
    out = tmp_path / "out" / "results.json"
    assert json.loads(out.read_text()) == {
        "exp_id": "E1",
        "dataset_version": "v1",
        "corpus_snapshot": "s1",
        "case_ids_hash": case_ids_hash(["q1", "q2"]),
        "n_cases": 2,
        "metrics": [{"name": "recall@1"} | halved, {"name": "ndcg@1"} | halved],
    }
    run.main(argv(tmp_path, out=str(tmp_path / "again.json")))
    assert (tmp_path / "again.json").read_text() == out.read_text()
    assert list(out.parent.iterdir()) == [out]


def test_identical_configs_give_a_zero_delta_and_interval(tmp_path, monkeypatch):
    setup_g2(tmp_path, monkeypatch, build_index(tmp_path))
    run.main(argv(tmp_path, proposed="c0"))
    result = json.loads((tmp_path / "out" / "results.json").read_text())
    assert [(m["delta"], m["ci_95"]) for m in result["metrics"]] == [(0.0, [0.0, 0.0])] * 2


@pytest.mark.parametrize("variant", ["c0", "c2"])
def test_shipped_e1_configs(variant):
    name = "baseline" if variant == "c0" else "proposed"
    config = run.load_config(Path(__file__).parents[1] / "configs" / f"e1_{name}_{variant}.yaml")
    assert (config.variant, config.k, config.qdrant_path) == (variant, 10, "data/interim/e1/qdrant")


def assert_fails(tmp_path: Path, args: list[str], error: type[BaseException], message: str) -> None:
    with pytest.raises(error, match=message):
        run.main(args)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"dataset_version": "v2"}, "q1 has dataset_version 'v1', not 'v2'"),
        ({"corpus_snapshot": "s2"}, "q1 has corpus_snapshot 's1', not 's2'"),
        ({"exp_id": "E9"}, "unknown experiment 'E9'"),
    ],
)
def test_wrong_arguments_fail_and_write_nothing(tmp_path, monkeypatch, change, message):
    setup_g2(tmp_path, monkeypatch, build_index(tmp_path))
    assert_fails(tmp_path, argv(tmp_path, **change), SystemExit, message)


@pytest.mark.parametrize(
    ("second_row", "message"),
    [
        ({"dataset_version": "v0"}, "q2 has dataset_version 'v0'"),
        ({"corpus_snapshot": "s0"}, "q2 has corpus_snapshot 's0'"),
        ({"id": "q1"}, "case ids are not unique"),
    ],
)
def test_every_row_is_checked(tmp_path, monkeypatch, second_row, message):
    first, second = build_index(tmp_path)
    setup_g2(tmp_path, monkeypatch, [first, second | second_row])
    assert_fails(tmp_path, argv(tmp_path), SystemExit, message)


@pytest.mark.parametrize(
    ("yaml_text", "error", "message"),
    [
        ("variant: [c2\n", yaml.YAMLError, "expected ',' or ']'"),
        ("variant: c2\nk: 1\n", ValidationError, "qdrant_path\n  Field required"),
        ("variant: c2\nk: 0\nqdrant_path: q\n", ValidationError, "greater than or equal to 1"),
        ("variant: c2\nk: 1\nqdrant_path: q\nx: 1\n", ValidationError, "Extra inputs are not"),
    ],
)
def test_bad_config_fails_after_a_good_baseline(tmp_path, monkeypatch, yaml_text, error, message):
    setup_g2(tmp_path, monkeypatch, build_index(tmp_path))
    args = argv(tmp_path, proposed="bad")
    (tmp_path / "bad.yaml").write_text(yaml_text)
    assert_fails(tmp_path, args, error, message)


def test_existing_output_is_kept_and_no_model_is_loaded(tmp_path, monkeypatch):
    setup_g2(tmp_path, monkeypatch, build_index(tmp_path))
    monkeypatch.setattr(run, "qwen_embedder", lambda: pytest.fail("model was loaded"))
    out = tmp_path / "old.json"
    out.write_text("recorded")
    with pytest.raises(SystemExit, match="already exists"):
        run.main(argv(tmp_path, out=str(out)))
    assert out.read_text() == "recorded"


def test_zero_cases_is_an_error(tmp_path, monkeypatch):
    setup_g2(tmp_path, monkeypatch, build_index(tmp_path), test_documents="d\n")
    assert_fails(tmp_path, argv(tmp_path), SystemExit, "no cases in the dev split")


def test_split_test_warns_and_scores_only_test_rows(tmp_path, monkeypatch, capsys):
    rows = build_index(tmp_path)
    invented = rows[0] | {"id": "dev-only", "document_id": "other"}
    setup_g2(tmp_path, monkeypatch, [*rows, invented], test_documents="d\n")
    run.main([*argv(tmp_path), "--split", "test"])
    assert "WARNING: reading the locked test split" in capsys.readouterr().err
    assert json.loads((tmp_path / "out" / "results.json").read_text())["n_cases"] == 2


@pytest.mark.parametrize(
    ("proposed", "message"),
    [
        ({"m": {"q2": 1.0}}, "different case ids"),
        ({"other": {"q1": 1.0}}, "different metrics"),
    ],
)
def test_configs_must_score_the_same_cases(tmp_path, monkeypatch, proposed, message):
    setup_g2(tmp_path, monkeypatch, build_index(tmp_path))
    fake = {"c0.yaml": {"m": {"q1": 1.0}}, "c2.yaml": proposed}
    monkeypatch.setitem(run.EXPERIMENTS, "E1", lambda rows, config: fake[config.name])
    assert_fails(tmp_path, argv(tmp_path), SystemExit, message)


def test_failed_write_leaves_no_file(tmp_path, monkeypatch):
    setup_g2(tmp_path, monkeypatch, build_index(tmp_path))

    def refuse(source, target):
        raise OSError("disk full")

    monkeypatch.setattr(run.os, "replace", refuse)
    with pytest.raises(OSError, match="disk full"):
        run.main(argv(tmp_path))
    assert list((tmp_path / "out").iterdir()) == []


def drop_one_point(tmp_path: Path, monkeypatch) -> None:
    qdrant = QdrantClient(path=str(tmp_path / "qdrant"))
    points, _ = qdrant.scroll("chunks_c2", limit=1)
    qdrant.delete("chunks_c2", [points[0].id])
    qdrant.close()


def edit_filing(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "d.txt").write_text(TEXT.replace("one vote", "two votes"))


def change_model_revision(tmp_path: Path, monkeypatch) -> None:
    newer = run.EMBEDDING_MODEL.model_copy(update={"version": "newer"})
    monkeypatch.setattr(run, "EMBEDDING_MODEL", newer)


@pytest.mark.parametrize(
    ("damage", "variant"),
    [(drop_one_point, "c2"), (edit_filing, "c0"), (change_model_revision, "c0")],
)
def test_stale_or_partial_index_fails(tmp_path, monkeypatch, damage, variant):
    setup_g2(tmp_path, monkeypatch, build_index(tmp_path))
    damage(tmp_path, monkeypatch)
    if variant == "c0":  # a damaged c2 index is only found after the c0 baseline has been scored
        monkeypatch.setattr(run, "qwen_embedder", lambda: pytest.fail("model was loaded"))
    message = f"chunks_{variant} does not match the current corpus for d"
    assert_fails(tmp_path, argv(tmp_path), SystemExit, message)


def test_unbuilt_index_fails_before_the_model_is_loaded(tmp_path, monkeypatch):
    setup_g2(tmp_path, monkeypatch, build_index(tmp_path))
    monkeypatch.setattr(run, "qwen_embedder", lambda: pytest.fail("model was loaded"))
    args = argv(tmp_path)
    config = tmp_path / "c0.yaml"
    config.write_text(config.read_text().replace("qdrant\n", "typo\n"))
    assert_fails(tmp_path, args, SystemExit, "no chunks_c0 collection in")
