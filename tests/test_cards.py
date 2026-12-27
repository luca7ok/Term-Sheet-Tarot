from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from tarot.slice.cards import card_for, card_name, load_card_mapping

MAPPING_PATH = Path(__file__).parents[1] / "rules" / "card_mapping.yaml"


def test_spec_example_is_the_5_of_pentacles_reversed():
    card = card_for("economics", 50, worse_than_benchmark=True)
    assert (card.suit, card.rank, card.orientation) == ("pentacles", 5, "reversed")


@pytest.mark.parametrize(
    "score, rank",
    [(0, 1), (10, 1), (11, 2), (40, 4), (41, 5), (50, 5), (51, 6), (90, 9), (91, 10), (100, 10)],
)
def test_rank_boundaries(score, rank):
    assert card_for("economics", score, worse_than_benchmark=False).rank == rank


@pytest.mark.parametrize(
    "score, worse, orientation",
    [(39, False, "upright"), (40, False, "reversed"), (0, True, "reversed"), (0, False, "upright")],
)
def test_orientation_boundaries(score, worse, orientation):
    assert card_for("economics", score, worse_than_benchmark=worse).orientation == orientation


@pytest.mark.parametrize(
    "domain, suit", [("economics", "pentacles"), ("control", "swords"), ("future", "wands")]
)
def test_each_domain_has_its_suit(domain, suit):
    assert card_for(domain, 50, worse_than_benchmark=False).suit == suit


def test_unknown_domain_raises():
    with pytest.raises(ValueError, match="^'luck' is not a valid Domain$"):
        card_for("luck", 50, worse_than_benchmark=False)


@pytest.mark.parametrize("score", [-1, 101])
def test_score_outside_0_to_100_raises(score):
    with pytest.raises(ValueError, match=f"^score must be from 0 to 100, not {score}$"):
        card_for("economics", score, worse_than_benchmark=False)


@pytest.mark.parametrize(
    "score, worse, name",
    [
        (10, False, "Ace of Pentacles, upright"),
        (11, False, "2 of Pentacles, upright"),
        (100, True, "10 of Pentacles, reversed"),
    ],
)
def test_card_name(score, worse, name):
    assert card_name(card_for("economics", score, worse_than_benchmark=worse)) == name


SUITS = {"economics": "pentacles", "control": "swords", "future": "wands"}
RANK = {"step": 10, "min": 1, "max": 10}


def test_smallest_and_largest_allowed_values_load(tmp_path):
    path = tmp_path / "mapping.yaml"
    for reversed_at in (0, 100):
        data = {
            "version": "1",
            "suits": SUITS,
            "rank": {"step": 1, "min": 1, "max": 1},
            "reversed_at": reversed_at,
        }
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        assert load_card_mapping(path).model_dump() == data


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"extra": 1}, "extra\n  Extra inputs are not permitted"),
        ({"rank": RANK | {"extra": 1}}, "rank.extra\n  Extra inputs are not permitted"),
        (
            {"suits": SUITS | {"luck": "wands"}},
            "Input should be 'economics', 'control' or 'future'",
        ),
        ({"suits": SUITS | {"future": "cups"}}, "Input should be 'pentacles', 'swords' or 'wands'"),
        ({"suits": {"economics": "pentacles"}}, "suits must have exactly the domains"),
        ({"suits": SUITS | {"future": "swords"}}, "each domain needs its own suit"),
        ({"version": " "}, "version\n  String should match pattern"),
        ({"rank": RANK | {"step": 0}}, "rank.step\n  Input should be greater than or equal to 1"),
        ({"rank": RANK | {"step": 10.0}}, "rank.step\n  Input should be a valid integer"),
        ({"rank": RANK | {"min": 0}}, "rank.min\n  Input should be greater than or equal to 1"),
        ({"rank": RANK | {"max": 11}}, "rank.max\n  Input should be less than or equal to 10"),
        ({"rank": RANK | {"min": 6, "max": 5}}, "rank min must not be above max"),
        ({"reversed_at": -1}, "reversed_at\n  Input should be greater than or equal to 0"),
        ({"reversed_at": 101}, "reversed_at\n  Input should be less than or equal to 100"),
        ({"reversed_at": "40"}, "reversed_at\n  Input should be a valid integer"),
    ],
)
def test_malformed_mapping_is_rejected(tmp_path, overrides, message):
    path = tmp_path / "mapping.yaml"
    data = yaml.safe_load(MAPPING_PATH.read_text(encoding="utf-8")) | overrides
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValidationError, match=message):
        load_card_mapping(path)
