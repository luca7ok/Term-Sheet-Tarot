from math import log2

import pytest

from tarot.retrieval.evaluate import ndcg_at_k, recall_at_k, relevant
from tarot.schemas import Span


def s(start, end):
    return Span(start=start, end=end)


def test_metrics_hand_example():
    gold = [s(10, 20), s(50, 60)]
    ranked = [s(0, 5), s(15, 30), s(45, 55)]
    doc = [*ranked, s(70, 80)]
    assert not relevant(s(20, 30), gold)
    assert recall_at_k(gold, ranked, 2) == 0.5
    assert recall_at_k(gold, ranked, 3) == 1.0
    hit2, hit3 = 1 / log2(3), 1 / log2(4)
    assert ndcg_at_k(gold, ranked, doc, 2) == pytest.approx(hit2 / (1 + hit2))
    assert ndcg_at_k(gold, ranked, doc, 3) == pytest.approx((hit2 + hit3) / (1 + hit2))
