import json
import re

import pytest

from tarot.synthetic.term_sheets import write_corpus


@pytest.mark.parametrize("seed", [0, 99999])
def test_train_seed_at_boundaries_is_accepted(tmp_path, seed):
    out = tmp_path / f"train-{seed}"
    assert write_corpus(1, seed, out, split="train") == 1
    assert (out / f"syn-{seed}-00000.txt").is_file()


def test_eval_seed_at_boundary_is_accepted(tmp_path):
    out = tmp_path / "eval-100000"
    assert write_corpus(1, 100000, out, split="eval") == 1
    assert (out / "syn-100000-00000.txt").is_file()


@pytest.mark.parametrize("seed", [-1, 100000])
def test_train_rejects_out_of_range_seed_without_writing(tmp_path, seed):
    out = tmp_path / "new" / "corpus"
    message = f"training seed must be in [0, 100000), got {seed}"
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        write_corpus(1, seed, out, split="train")
    assert not out.parent.exists()


@pytest.mark.parametrize("seed", [-1, 99999])
def test_eval_rejects_out_of_range_seed_without_writing(tmp_path, seed):
    out = tmp_path / "new" / "corpus"
    message = f"evaluation seed must be at least 100000, got {seed}"
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        write_corpus(1, seed, out, split="eval")
    assert not out.parent.exists()


def test_legacy_cli_still_writes_train_and_eval_corpora(tmp_path):
    from tarot.synthetic.__main__ import main

    main(["--n", "1", "--seed", "99999", "--out", str(tmp_path / "train")])
    assert (tmp_path / "train" / "syn-99999-00000.txt").is_file()
    main(
        [
            "--n",
            "1",
            "--seed",
            "100000",
            "--split",
            "eval",
            "--out",
            str(tmp_path / "eval"),
        ]
    )
    assert (tmp_path / "eval" / "syn-100000-00000.txt").is_file()


@pytest.mark.parametrize("seed", [-1, 100000])
def test_export_rejects_non_train_seed_without_writing(tmp_path, seed):
    from tarot.synthetic.sft import export_sft

    out = tmp_path / "new" / "sft.jsonl"
    message = f"training seed must be in [0, 100000), got {seed}"
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        export_sft(1, seed, out)
    assert not out.parent.exists()


def test_export_writes_one_row_per_clause_with_prompt_target_seed_and_document_id(tmp_path):
    from tarot.ontology.clauses import ClauseType
    from tarot.synthetic.sft import export_sft

    out = tmp_path / "sft.jsonl"
    assert export_sft(1, 99999, out) == (5, 0)
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(rows) == 5
    assert {row["clause_type"] for row in rows} == {t.value for t in ClauseType}
    for row in rows:
        assert set(row) == {"prompt", "target", "seed", "document_id", "clause_type"}
        assert row["seed"] == 99999
        assert row["document_id"] == "syn-99999-00000"
        assert [message["role"] for message in row["prompt"]] == ["system", "user"]
        assert isinstance(row["target"], dict)


def _write_rows(tmp_path, n=12, seed=0):
    from tarot.synthetic.sft import export_sft

    out = tmp_path / f"sft-{seed}.jsonl"
    written, skipped = export_sft(n, seed, out)
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(rows) == written
    assert written + skipped == 5 * n
    return rows


def _replay(row):
    import httpx

    from tarot.llm import LlmClient
    from tarot.ontology.clauses import ClauseType
    from tarot.schemas.extraction import ClauseSpan
    from tarot.slice.extract import extract_span

    match = re.fullmatch(
        r"<(?P<tag>span-[0-9a-f]{16})>\n(?P<text>.*)\n</(?P=tag)>",
        row["prompt"][1]["content"],
        re.DOTALL,
    )
    assert match is not None
    text = match["text"]
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(row["target"])}}]},
        )

    client = LlmClient(httpx.Client(transport=httpx.MockTransport(handler)))
    clause = extract_span(
        text,
        ClauseSpan(start=0, end=len(text), chunk_id="sft"),
        document_id=row["document_id"],
        clause_id="sft",
        client=client,
        clause_type=ClauseType(row["clause_type"]),
    )
    return clause, requests, text


def test_targets_pass_the_extraction_check_and_prompt_matches_w1_03(tmp_path):
    from tarot.ontology.clauses import ClauseType
    from tarot.schemas.extraction import ATTRIBUTES
    from tarot.schemas.status import Status

    for row in _write_rows(tmp_path):
        clause, requests, text = _replay(row)
        assert len(requests) == 1
        assert requests[0]["messages"] == row["prompt"]
        assert clause.status is Status.ok
        assert clause.clause_type == ClauseType(row["clause_type"])
        assert clause.attributes.model_dump(exclude_none=True)
        model = ATTRIBUTES[clause.clause_type]
        for name, item in row["target"].items():
            if name == "series":
                assert isinstance(item, str) and item
            else:
                assert name in model.model_fields
                assert isinstance(item, dict)
                assert set(item) == {"value", "quote"}
                assert item["value"] is not None and item["quote"]
        for name in model.model_fields:
            stated = getattr(clause.attributes, name) is not None
            assert (name in row["target"]) == stated
        for evidence in clause.evidence.values():
            assert evidence.is_verbatim(text)
            assert text[evidence.span.start : evidence.span.end] == evidence.quote


def test_null_targets_exist_for_every_optional_attribute(tmp_path):
    from tarot.ontology.clauses import ClauseType
    from tarot.schemas.extraction import ATTRIBUTES

    seen = {t: {name: False for name in ATTRIBUTES[t].model_fields} for t in ClauseType}
    for row in _write_rows(tmp_path):
        clause, requests, _ = _replay(row)
        assert len(requests) == 1
        clause_type = ClauseType(row["clause_type"])
        for name in seen[clause_type]:
            if getattr(clause.attributes, name) is None:
                seen[clause_type][name] = True
    missing = {
        t: [name for name, ok in attrs.items() if not ok]
        for t, attrs in seen.items()
        if not all(attrs.values())
    }
    assert missing == {}


def test_export_covers_cumulative_dividends_and_original_issue_price(tmp_path):
    from tarot.ontology.clauses import ClauseType
    from tarot.schemas.extraction import DividendsIncluded

    cumulative = False
    issue_price = False
    for row in _write_rows(tmp_path):
        if row["clause_type"] != ClauseType.liquidation_preference.value:
            continue
        clause, requests, _ = _replay(row)
        assert len(requests) == 1
        attributes = clause.liquidation_terms()
        cumulative |= attributes.dividends_included == DividendsIncluded.cumulative
        issue_price |= attributes.original_issue_price is not None
    assert cumulative
    assert issue_price


def test_export_contains_no_g1_document_id(tmp_path):
    from tarot.retrieval.index_g1 import G1
    from tarot.synthetic.sft import export_sft

    g1_ids = {task["data"]["document_id"] for task in json.loads(G1.read_text())}
    out = tmp_path / "sft.jsonl"
    export_sft(2, 0, out)
    raw = out.read_text()
    rows = [json.loads(line) for line in raw.splitlines()]
    assert {row["document_id"] for row in rows}.isdisjoint(g1_ids)
    assert not any(g1_id in raw for g1_id in g1_ids)


def test_same_seed_is_byte_identical_across_hash_seeds(tmp_path):
    import os
    import subprocess
    import sys

    outputs = []
    for hash_seed in ("1", "2"):
        out = tmp_path / f"sft-{hash_seed}.jsonl"
        env = {**os.environ, "PYTHONHASHSEED": hash_seed}
        subprocess.run(
            [
                sys.executable,
                "-m",
                "tarot.synthetic",
                "export-sft",
                "--n",
                "6",
                "--seed",
                "0",
                "--out",
                str(out),
            ],
            check=True,
            env=env,
            capture_output=True,
        )
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]
    assert 0 < len(outputs[0].splitlines()) <= 30


def test_failed_write_leaves_no_partial_file(tmp_path):
    from tarot.synthetic.sft import export_sft

    out = tmp_path / "sft.jsonl"
    out.mkdir()
    with pytest.raises(OSError, match="Is a directory"):
        export_sft(1, 0, out)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["sft.jsonl"]


def test_invalid_example_raises_and_writes_no_file(tmp_path, monkeypatch):
    import tarot.synthetic.sft as sft

    real = sft._clause_example
    calls = 0

    def broken(rng, clause, index):
        nonlocal calls
        calls += 1
        body, target = real(rng, clause, index)
        return (body, {"multiple": {"value": 99, "quote": "x"}}) if calls == 2 else (body, target)

    monkeypatch.setattr(sft, "_clause_example", broken)
    out = tmp_path / "new" / "sft.jsonl"
    with pytest.raises(ValueError, match="expected one ok extraction"):
        sft.export_sft(1, 0, out)
    assert not out.exists()
    assert not out.parent.exists()


def test_export_sft_cli_writes_under_data_synthetic_by_default(tmp_path):
    import os
    import subprocess
    import sys

    subprocess.run(
        [sys.executable, "-m", "tarot.synthetic", "export-sft", "--n", "1", "--seed", "5"],
        check=True,
        cwd=tmp_path,
        env=os.environ,
        capture_output=True,
    )
    out = tmp_path / "data" / "synthetic" / "sft.jsonl"
    assert out.is_file()
    assert len(out.read_text().splitlines()) == 5


def test_export_deduplicates_prompts_and_prints_counts(tmp_path, capsys):
    from tarot.synthetic.__main__ import main

    out = tmp_path / "sft.jsonl"
    main(["export-sft", "--n", "30", "--seed", "0", "--out", str(out)])
    printed = capsys.readouterr().out
    match = re.search(r"wrote (\d+) rows, skipped (\d+) duplicate prompts", printed)
    assert match is not None
    written, skipped = map(int, match.groups())
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(rows) == written
    assert skipped > 0
    assert written + skipped == 5 * 30
    keys = [(row["clause_type"], json.dumps(row["prompt"], sort_keys=True)) for row in rows]
    assert len(keys) == len(set(keys))


def test_duplicate_prompt_with_different_target_raises_and_writes_no_file(tmp_path, monkeypatch):
    import tarot.synthetic.sft as sft

    real = sft._clause_example
    first = {}

    def conflicting(rng, clause, index):
        body, target = real(rng, clause, index)
        if index == 0:
            first[clause.clause_type] = (body, target)
            return body, target
        body0, target0 = first[clause.clause_type]
        return body0, {**target0, "series": "Seed"}

    monkeypatch.setattr(sft, "_clause_example", conflicting)
    out = tmp_path / "new" / "sft.jsonl"
    with pytest.raises(ValueError, match="two different targets"):
        sft.export_sft(2, 0, out)
    assert not out.exists()
    assert not out.parent.exists()


def test_export_covers_all_four_stated_seniority_values(tmp_path):
    from tarot.ontology.clauses import ClauseType
    from tarot.schemas.extraction import StatedSeniority

    seen = set()
    for row in _write_rows(tmp_path):
        if row["clause_type"] != ClauseType.liquidation_preference.value:
            continue
        clause, requests, _ = _replay(row)
        assert len(requests) == 1
        seniority = clause.liquidation_terms().seniority
        if seniority is not None:
            seen.add(seniority)
    assert seen == set(StatedSeniority)


def test_series_names_vary_and_every_clause_type_has_named_and_unnamed_rows(tmp_path):
    from tarot.ontology.clauses import ClauseType

    names = set()
    rows = _write_rows(tmp_path)
    for clause_type in ClauseType:
        same_type = [row for row in rows if row["clause_type"] == clause_type.value]
        named = [row for row in same_type if "series" in row["target"]]
        unnamed = [row for row in same_type if "series" not in row["target"]]
        assert named, clause_type
        assert unnamed, clause_type
        for row in named:
            clause, requests, text = _replay(row)
            assert len(requests) == 1
            assert clause.series == row["target"]["series"]
            assert row["target"]["series"] in text
            names.add(row["target"]["series"])
    assert names == {"Seed", "Series A", "Series B", "Series A-1"}


def test_export_includes_method_with_pay_to_play_false(tmp_path):
    from tarot.ontology.clauses import ClauseType

    found = False
    for row in _write_rows(tmp_path):
        if row["clause_type"] != ClauseType.anti_dilution.value:
            continue
        clause, requests, _ = _replay(row)
        assert len(requests) == 1
        attributes = clause.attributes
        if attributes.method is not None and attributes.pay_to_play is False:
            found = True
            assert row["target"]["pay_to_play"]["value"] is False
    assert found


def test_export_targets_cover_every_enum_value_and_both_booleans(tmp_path):
    from tarot.ontology.clauses import (
        AntiDilutionMethod,
        ClauseType,
        DragHolder,
        VetoMatter,
        VotingThreshold,
    )
    from tarot.schemas.extraction import DividendsIncluded, StatedSeniority

    seniors = set()
    dividends = set()
    participating = set()
    methods = set()
    pay_to_play = set()
    holders = set()
    carve_outs = set()
    matters = set()
    thresholds = set()
    for row in _write_rows(tmp_path, n=20):
        clause, requests, _ = _replay(row)
        assert len(requests) == 1
        attributes = clause.attributes
        match clause.clause_type:
            case ClauseType.liquidation_preference:
                terms = clause.liquidation_terms()
                if terms.seniority is not None:
                    seniors.add(terms.seniority)
                if terms.dividends_included is not None:
                    dividends.add(terms.dividends_included)
                if terms.participating is not None:
                    participating.add(terms.participating)
            case ClauseType.anti_dilution:
                if attributes.method is not None:
                    methods.add(attributes.method)
                if attributes.pay_to_play is not None:
                    pay_to_play.add(attributes.pay_to_play)
            case ClauseType.drag_along:
                if attributes.trigger_holders is not None:
                    holders |= attributes.trigger_holders
                if attributes.founder_carve_outs is not None:
                    carve_outs.add(attributes.founder_carve_outs)
            case ClauseType.protective_provisions:
                if attributes.veto_matters is not None:
                    matters |= attributes.veto_matters
                if attributes.voting_threshold is not None:
                    thresholds.add(attributes.voting_threshold)
    assert seniors == set(StatedSeniority)
    assert dividends == set(DividendsIncluded)
    assert participating == {True, False}
    assert methods == set(AntiDilutionMethod)
    assert pay_to_play == {True, False}
    assert holders == set(DragHolder)
    assert carve_outs == {True, False}
    assert matters == set(VetoMatter)
    assert thresholds == set(VotingThreshold)
