import json
from pathlib import Path

from tarot.golden import g2
from tarot.golden.labelstudio import from_export

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "data/golden/g1_extraction/g1.json"
G2 = ROOT / "data/golden/g2_qa"


def test_g2_file_is_what_the_generator_makes_from_g1():
    rows = [json.loads(line) for line in (G2 / "generated.jsonl").read_text().splitlines()]
    gold = from_export(json.loads(G1.read_text(encoding="utf-8")))
    assert rows == g2.generate(gold, rows[0]["dataset_version"], rows[0]["corpus_snapshot"])


def test_g2_test_split_names_g1_documents_with_rows():
    test = (G2 / "test_documents.txt").read_text().split()
    rows = {json.loads(line)["document_id"] for line in (G2 / "generated.jsonl").open()}
    assert len(test) == len(set(test)) == 8
    assert set(test) <= rows
