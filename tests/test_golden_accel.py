import json
import os
import subprocess
import sys

import pytest
from test_golden import task

from tarot.golden import g2, prelabel, prelabel_recall
from tarot.golden.labelstudio import from_export
from tarot.ingest.parse import parse_file
from tarot.ontology.clauses import ClauseType
from tarot.schemas import DocumentSource

CHARTER = """1. Liquidation Preference.
Upon any liquidation, holders of Series A receive one times the original price.
2. Protective Provisions.
The Corporation shall not, without consent of the Series A holders, amend this charter.
3. Board of Directors.
The board of directors may adopt bylaws and appoint officers.
4. Voting.
5. Board of Directors.
The holders of Series A, voting separately, shall elect two directors.
6. Liquidation Notices.
Notice of any liquidation shall be mailed.
"""
LP = ClauseType.liquidation_preference
PP = ClauseType.protective_provisions
BC = ClauseType.board_composition


def test_prelabel_headings(tmp_path):
    (tmp_path / "d.txt").write_text(CHARTER)
    parsed = parse_file(tmp_path / "d.txt", "d", DocumentSource.UPLOAD)
    found = prelabel.prelabel(parsed)
    assert [(t, parsed.text[s:e].splitlines()[0][:12]) for s, e, t in found] == [
        (LP, "Upon any liq"),
        (PP, "The Corporat"),
        (BC, "The holders "),
    ]
    assert parsed.text[found[0][0] : found[0][1]].endswith("original price.")
    out = prelabel.tasks([parsed])[0]["predictions"][0]
    assert out["model_version"] == "headings-v1"
    assert out["result"][0]["value"]["labels"] == ["liquidation_preference"]
    assert out["result"][0]["to_name"] == "text"


def test_prelabel_refuses_pilot(tmp_path):
    (tmp_path / "pilot.txt").write_text("a\nb\n")
    (tmp_path / "main.txt").write_text("b\nc\n")
    with pytest.raises(SystemExit, match=r"refusing.*\['b'\]"):
        prelabel.main([str(tmp_path), str(tmp_path / "main.txt"), "--out", str(tmp_path / "o")])


def test_g2_rows(tmp_path):
    text = "x" * 40
    export = [
        task(
            "d",
            text,
            (5, 20, LP.value, {"multiple": 2, "participating": True, "cap": 3}),
            (25, 35, "anti_dilution", {"method": "full_ratchet", "pay_to_play": False}),
        )
    ]
    path = tmp_path / "e.json"
    path.write_text(json.dumps(export))
    out = tmp_path / "g.jsonl"
    g2.main(
        [str(path), "--out", str(out), "--dataset-version", "g2-v1.0", "--corpus-snapshot", "s"]
    )
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert [r["id"] for r in rows] == [f"g2-gen-000{i}" for i in range(1, 7)]
    assert [r["question_type"] for r in rows] == ["factoid", "factoid", "benchmark"] * 2
    assert rows[0]["expected_answer"] == "2x the original price."
    assert rows[1]["expected_answer"] == "Yes, participating with a 3x cap."
    assert rows[2]["expected_answer"].startswith("Differs from the NVCA default: multiple 2.0")
    assert rows[3]["expected_answer"] == "full ratchet."
    assert rows[5]["expected_answer"] == (
        "Differs from the NVCA default: method full ratchet (default broad based weighted average)."
    )
    assert rows[0]["supporting_spans"] == [{"chunk_id": None, "start": 5, "end": 20}]
    assert rows[4]["answerable"] is True and rows[4]["corpus_snapshot"] == "s"


def test_recall_hand_example():
    gold = [("d", 0, 10, LP), ("d", 20, 30, "anti_dilution")]
    pre = [("d", 0, 6, LP), ("d", 22, 25, "anti_dilution"), ("d", 40, 50, LP)]
    res = prelabel_recall.score(gold, pre)
    # LP gold covered 6/10 -> found. AD covered 3/10 -> missed. Third pre-label matches no gold.
    assert res[LP.value] == (1.0, 0.5)
    assert res["anti_dilution"] == (0.0, 0.0)
    assert res["all"] == (0.5, pytest.approx(1 / 3))


def test_g2_skips_conflicting_factoids_but_preserves_unambiguous_ones(caplog):
    from tarot.golden.labelstudio import from_export

    gold = from_export(
        [
            task(
                "d",
                "x" * 20,
                (0, 10, LP, {"multiple": 1, "participating": False}),
                (10, 20, LP, {"multiple": 2, "participating": False}),
            )
        ]
    )
    rows = g2.generate(gold, "v", "s")
    factoids = [r for r in rows if r["question_type"] == "factoid"]
    assert {r["question"] for r in factoids} == {"Is the liquidation preference participating?"}
    assert {r["expected_answer"] for r in factoids} == {"No, non-participating."}
    assert "review manually" in caplog.text
    assert not any(r["question_type"] == "benchmark" for r in rows)
    assert "compare with the NVCA default?" in caplog.text


def test_g2_series_that_agree_share_one_row():
    a = (0, 10, LP.value, {"multiple": 1, "participating": False})
    b = (12, 20, LP.value, {"multiple": 1, "participating": True})
    rows = g2.generate(from_export([task("d", "x" * 40, a, b)]), "v", "s")
    multiple = [r for r in rows if "multiple" in r["question"]]
    assert len(multiple) == 1
    assert [s["start"] for s in multiple[0]["supporting_spans"]] == [0, 12]
    assert not any("participating" in r["question"] for r in rows)


def test_g2_asks_about_pay_to_play_only_when_the_span_holds_the_evidence():
    def questions(*pay_to_play):
        regions = [
            (i * 10, i * 10 + 10, "anti_dilution", {"method": "full_ratchet", "pay_to_play": p})
            for i, p in enumerate(pay_to_play)
        ]
        rows = g2.generate(from_export([task("d", "x" * 20, *regions)]), "v", "s")
        return {r["question"] for r in rows}

    asked = "Does the anti-dilution protection include pay-to-play?"
    compared = "How does the anti dilution clause compare with the NVCA default?"
    method = "Which anti-dilution method applies to the preferred stock?"
    assert {asked, compared, method} == questions(False)
    assert {method} == questions(True)
    assert {method} == questions(True, False)


def test_g2_benchmark_answer_does_not_depend_on_set_order():
    probe = (
        "from tarot.golden.g2 import generate\n"
        "from tarot.golden.labelstudio import GoldClause\n"
        "from tarot.ontology.clauses import ProtectiveProvisions, VetoMatter\n"
        "from tarot.schemas import Span\n"
        "matters = frozenset(sorted(VetoMatter, reverse=True))\n"
        "clause = ProtectiveProvisions(veto_matters=matters, voting_threshold='supermajority')\n"
        "gold = {'d': [GoldClause(span=Span(start=0, end=10), clause=clause)]}\n"
        "rows = generate(gold, 'v', 's')\n"
        "print([r['expected_answer'] for r in rows if r['question_type'] == 'benchmark'][0])\n"
    )
    answers = {
        subprocess.run(
            [sys.executable, "-c", probe],
            env={**os.environ, "PYTHONHASHSEED": str(seed)},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        for seed in range(8)
    }
    assert answers == {
        "Differs from the NVCA default: voting threshold supermajority (default majority)."
    }


SNAP_TEXT = (
    "2. Liquidation.\n\n"
    "(a) Series A Preference. In the event of any liquidation, the holders of\n"
    "Series A shall be paid one times the original price, before any payment to\n"
    "the Common Stock.\n\n"
    "3. Protective Provisions. As long as any Preferred Stock is outstanding,\n"
    "the Corporation shall not, without consent of the Preferred Majority: (i) amend\n"
    "this charter; or\n\n"
    "(ii) pay dividends on the Common Stock\n\n"
    "7\n\n"
    "of the Corporation.\n\n"
    "4. Status of Converted Stock. Converted shares are retired."
)


def _at(text, phrase, end=False):
    i = text.index(phrase)
    return i + len(phrase) if end else i


def test_snap_widens_line_edges_and_drops_numbers_and_headings():
    t = SNAP_TEXT
    # quoted from wrapped lines: starts on the "(a)" number, ends mid-sentence at a line edge
    s, e = prelabel.snap(t, _at(t, "(a) Series A"), _at(t, "payment to", end=True))
    assert t[s:e] == t[_at(t, "In the event") : _at(t, "the Common Stock.", end=True)]
    # starts mid-sentence on the second line, ends on "; or": runs on through item (ii) and
    # across the page number "7", but stops before the next section
    s, e = prelabel.snap(
        t, _at(t, "the Corporation shall not"), _at(t, "this charter; or", end=True)
    )
    assert t[s:].startswith("As long as any Preferred Stock")
    assert t[:e].endswith("on the Common Stock\n\n7\n\nof the Corporation.")


def test_snap_keeps_sentences_that_only_look_like_headings():
    t = "For so long as PAR Capital Management, Inc. holds shares, it may elect one director."
    assert prelabel.snap(t, 0, len(t)) == (0, len(t))
    t = "x.\n\nSeries D. Consent of the holders of Series D is required."
    s, _ = prelabel.snap(t, t.index("Series D."), len(t))
    assert t[s:].startswith("Consent of the holders")


def test_snap_does_not_create_overlaps():
    t = "Aaa bbb ccc. Ddd eee fff.\n\nGgg hhh."
    # first region ends mid-sentence just before the second region, which starts mid-sentence
    regions = [(0, 7), (8, 24)]
    out = prelabel._snap_doc(t, regions)
    assert out[0][1] <= out[1][0]


def _llm_export(text):
    lp = (_at(text, "(a) Series A"), _at(text, "payment to", end=True), LP.value)
    attrs = {"multiple": 1, "participating": False, "seniority": "senior"}
    return [task("d", text, (*lp, attrs))]


def test_llm_tasks_snap_spans_and_keep_attributes(tmp_path):
    (tmp_path / "d.txt").write_text(SNAP_TEXT)
    parsed = parse_file(tmp_path / "d.txt", "d", DocumentSource.UPLOAD)
    pred = prelabel.llm_tasks([parsed], _llm_export(parsed.text))[0]["predictions"][0]
    assert pred["model_version"] == "g1-llm-v0"
    label, *attrs = pred["result"]
    assert label["value"]["text"].startswith("In the event of any liquidation")
    assert label["value"]["text"].endswith("the Common Stock.")
    assert {a["from_name"] for a in attrs} == {"multiple", "participating", "seniority"}
    assert all(a["id"] == label["id"] and a["to_name"] == "text" for a in attrs)
    # the predictions still validate as clauses once accepted as an annotation
    accepted = [{"data": {"document_id": "d", "text": parsed.text}, "annotations": [pred]}]
    clause = from_export(accepted)["d"][0].clause
    assert clause.multiple == 1 and clause.seniority == "senior"


def test_llm_tasks_refuse_text_that_differs_from_the_parse(tmp_path):
    (tmp_path / "d.txt").write_text(SNAP_TEXT)
    parsed = parse_file(tmp_path / "d.txt", "d", DocumentSource.UPLOAD)
    with pytest.raises(SystemExit, match="parsed text differs"):
        prelabel.llm_tasks([parsed], _llm_export(parsed.text + " changed"))


def test_prelabel_from_export_refuses_pilot(tmp_path):
    (tmp_path / "pilot.txt").write_text("d\n")
    (tmp_path / "main.txt").write_text("d\n")
    (tmp_path / "x.json").write_text("[]")
    args = [str(tmp_path), str(tmp_path / "main.txt"), "--from-export", str(tmp_path / "x.json")]
    with pytest.raises(SystemExit, match="refusing"):
        prelabel.main([*args, "--out", str(tmp_path / "o")])


def test_recall_scores_llm_pre_labels(tmp_path, capsys):
    (tmp_path / "d.txt").write_text(SNAP_TEXT)
    text = parse_file(tmp_path / "d.txt", "d", DocumentSource.UPLOAD).text
    gold = (_at(text, "In the event"), _at(text, "the Common Stock.", end=True), LP.value, {})
    (tmp_path / "gold.json").write_text(json.dumps([task("d", text, gold)]))
    (tmp_path / "llm.json").write_text(json.dumps(_llm_export(text)))
    prelabel_recall.main(
        [str(tmp_path), str(tmp_path / "gold.json"), "--pre-export", str(tmp_path / "llm.json")]
    )
    out = capsys.readouterr().out
    assert "all                      recall 1.00  precision 1.00" in out
    (tmp_path / "llm.json").write_text(json.dumps(_llm_export(text + " changed")))
    with pytest.raises(SystemExit, match="text differs"):
        prelabel_recall.main(
            [str(tmp_path), str(tmp_path / "gold.json"), "--pre-export", str(tmp_path / "llm.json")]
        )
