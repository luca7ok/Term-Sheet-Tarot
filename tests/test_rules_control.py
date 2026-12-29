import json

import httpx
import pytest
from pydantic import ValidationError
from test_locate import VARIANT
from test_locate import Document as IndexedDocument

from tarot.llm import LlmClient
from tarot.ontology.clauses import (
    BENCHMARK,
    AntiDilution,
    AntiDilutionMethod,
    BoardComposition,
    ClauseType,
)
from tarot.schemas import Span
from tarot.schemas.extraction import (
    AntiDilutionAttributes,
    BoardCompositionAttributes,
    ClauseSpan,
    Evidence,
    ExtractedClause,
    LiquidationPreferenceAttributes,
    to_gold,
)
from tarot.schemas.status import AttributeConflict, Status
from tarot.slice.extract import extract_span
from tarot.slice.locate import extract_document
from tarot.slice.rules import RULES_DIR, RuleError, RuleFile, rules_for, score_clause

AD = ClauseType.anti_dilution
BC = ClauseType.board_composition
BROAD = AntiDilutionMethod.broad_based_weighted_average
NARROW = AntiDilutionMethod.narrow_based_weighted_average
RATCHET = AntiDilutionMethod.full_ratchet
NONE = AntiDilutionMethod.none
TEXT = "x" * 200


def evidence(names):
    return {
        name: Evidence(quote=TEXT[i : i + 5], span=Span(start=i, end=i + 5))
        for i, name in enumerate(names)
    }


def clause(clause_type, status=Status.ok, **values):
    stated = {name: value for name, value in values.items() if value is not None}
    return ExtractedClause(
        document_id="d",
        clause_id=f"d/{clause_type}/1",
        clause_type=clause_type,
        status=status,
        spans=(ClauseSpan(start=0, end=len(TEXT), chunk_id="c1"),),
        attributes=stated,
        evidence=evidence(stated),
    )


def anti_dilution(method, pay_to_play, status=Status.ok):
    return clause(AD, status, method=method, pay_to_play=pay_to_play)


def board(investor, common, independent, status=Status.ok):
    return clause(
        BC, status, investor_seats=investor, common_seats=common, independent_seats=independent
    )


@pytest.mark.parametrize("clause_type", [AD, BC])
def test_both_files_load_as_drafts_with_the_draft_comment(clause_type):
    path = RULES_DIR / f"{clause_type.value}.yaml"
    assert path.read_text().splitlines()[0] == (
        "# Draft weights, to be calibrated in E8 (Week 12)."
    )
    rules = rules_for(clause_type)
    assert rules.clause_type is clause_type
    assert rules.version == "0.1-draft"


@pytest.mark.parametrize("clause_type", [AD, BC])
def test_benchmark_is_the_ontology_benchmark(clause_type):
    expected = BENCHMARK[clause_type].model_dump(exclude={"clause_type"})
    assert rules_for(clause_type).benchmark.model_dump() == expected


@pytest.mark.parametrize(
    ("method", "pay_to_play", "score", "deviations", "worse"),
    [
        (BROAD, False, 20, (), False),
        (RATCHET, False, 45, ("method",), True),
        (RATCHET, True, 40, ("method", "pay_to_play"), True),
        (NONE, True, 5, ("method", "pay_to_play"), False),
        (BROAD, True, 15, ("pay_to_play",), False),
        (NARROW, False, 35, ("method",), True),
        (NARROW, True, 30, ("method", "pay_to_play"), True),
        (NONE, False, 10, ("method",), False),
    ],
)
def test_anti_dilution_scores(method, pay_to_play, score, deviations, worse):
    result = score_clause(anti_dilution(method, pay_to_play), rules_for(AD))
    assert result.score == score
    assert result.deviations == deviations
    assert result.worse_than_benchmark is worse
    assert result.rules_version == "0.1-draft"
    assert result.base_rule_ids == ("AD-BASE",)


@pytest.mark.parametrize(
    ("seats", "score", "deviations", "worse"),
    [
        ((2, 2, 1), 20, (), False),
        ((3, 2, 1), 20, ("investor_seats",), False),
        ((4, 2, 1), 45, ("investor_seats",), True),
        ((2, 1, 0), 55, ("common_seats", "independent_seats"), True),
        ((1, 2, 0), 20, ("investor_seats", "independent_seats"), True),
        ((1, 2, 1), 10, ("investor_seats",), False),
        ((1, 0, 0), 55, ("investor_seats", "common_seats", "independent_seats"), True),
        ((0, 1, 0), 20, ("investor_seats", "common_seats", "independent_seats"), True),
    ],
)
def test_board_scores(seats, score, deviations, worse):
    result = score_clause(board(*seats), rules_for(BC))
    assert result.score == score
    assert result.deviations == deviations
    assert result.worse_than_benchmark is worse
    assert result.rules_version == "0.1-draft"


def test_board_rules_that_fire_are_named():
    assert score_clause(board(2, 1, 0), rules_for(BC)).fired == (
        ("BC-BASE", 20),
        ("BC-MAJORITY", 25),
        ("BC-NO-INDEPENDENT", 10),
    )
    assert score_clause(board(1, 2, 0), rules_for(BC)).fired == (
        ("BC-BASE", 20),
        ("BC-NO-INDEPENDENT", 10),
        ("BC-COMMON-MORE", -10),
    )


@pytest.mark.parametrize(
    ("seats", "majority"),
    [
        ((3, 2, 1), False),
        ((4, 2, 1), True),
        ((2, 1, 0), True),
        ((2, 2, 0), False),
        ((1, 0, 0), True),
        ((0, 1, 0), False),
        ((None, 2, 1), None),
        ((9, None, 1), None),
        ((9, 2, None), None),
        ((None, None, None), None),
    ],
)
def test_investor_majority(seats, majority):
    names = ("investor_seats", "common_seats", "independent_seats")
    attributes = BoardCompositionAttributes.model_validate(dict(zip(names, seats, strict=True)))
    assert attributes.investor_majority is majority


@pytest.mark.parametrize(
    ("extracted", "rules", "message"),
    [
        (anti_dilution(BROAD, None), AD, "cannot score a clause with null pay_to_play"),
        (anti_dilution(None, False), AD, "cannot score a clause with null method"),
        (board(None, 2, 1), BC, "cannot score a clause with null investor_seats"),
        (board(2, None, 1), BC, "cannot score a clause with null common_seats"),
        (board(2, 2, None), BC, "cannot score a clause with null independent_seats"),
    ],
)
def test_a_null_value_is_not_scored_as_false_or_zero(extracted, rules, message):
    with pytest.raises(RuleError, match=message):
        score_clause(extracted, rules_for(rules))


def conflicting(clause_type, name, one, other):
    pairs = ((one, Span(start=0, end=5)), (other, Span(start=5, end=10)))
    return ExtractedClause(
        document_id="d",
        clause_id=f"d/{clause_type}/1",
        clause_type=clause_type,
        status=Status.conflict_detected,
        spans=(ClauseSpan(start=0, end=len(TEXT), chunk_id="c1"),),
        conflicts=(AttributeConflict(attribute=name, pairs=pairs),),
    )


@pytest.mark.parametrize(
    ("extracted", "status"),
    [
        (clause(AD, Status.missing_evidence), "missing_evidence"),
        (conflicting(AD, "method", "full_ratchet", "broad_based_weighted_average"), "conflict"),
        (anti_dilution(BROAD, False, Status.needs_review), "needs_review"),
        (clause(BC, Status.missing_evidence), "missing_evidence"),
        (conflicting(BC, "investor_seats", 2, 3), "conflict"),
        (board(2, 2, 1, Status.needs_review), "needs_review"),
    ],
)
def test_a_clause_that_is_not_ok_gets_no_score(extracted, status):
    with pytest.raises(RuleError, match=f"cannot score a clause with status '{status}"):
        score_clause(extracted, rules_for(extracted.clause_type))


@pytest.mark.parametrize(
    ("extracted", "rules"),
    [
        (anti_dilution(BROAD, False), BC),
        (board(2, 2, 1), AD),
        (board(2, 2, 1), ClauseType.liquidation_preference),
    ],
)
def test_rules_of_another_clause_type_refuse_to_score(extracted, rules):
    message = f"{rules} rules cannot score the {extracted.clause_type} clause"
    with pytest.raises(RuleError, match=message):
        score_clause(extracted, rules_for(rules))


def rule_file(clause_type, *conditions, benchmark=None, extra=()):
    rules = [{"id": "BASE", "when": "true", "points": 20}]
    rules += [{"id": f"R{i}", "when": when, "points": 5} for i, when in enumerate(conditions)]
    return {
        "clause_type": clause_type,
        "version": "0.1-draft",
        "benchmark": benchmark if benchmark is not None else {},
        "rules": rules + list(extra),
    }


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (rule_file("board_composition", "investor_seats + 1 > 2"), "not allowed in a condition"),
        (rule_file("board_composition", "investor_seats == 'two'"), "cannot compare"),
        (rule_file("board_composition", "investor_majority > 1"), "cannot compare"),
        (rule_file("board_composition", "multiple > 1"), "not allowed in a condition"),
        (rule_file("anti_dilution", "method == 'half_ratchet'"), "cannot compare"),
        (rule_file("anti_dilution", "method"), "is not true or false"),
        (rule_file("anti_dilution", "investor_majority == true"), "not allowed in a condition"),
        (
            rule_file(
                "anti_dilution",
                extra=[{"id": "STEP", "when": "true", "points_per_step": 5, "step": 1, "over": 1}],
            ),
            "a stepped rule counts the multiple",
        ),
        (
            rule_file("anti_dilution", benchmark={"method": "full_ratchet"}),
            "benchmark method must be",
        ),
        (rule_file("board_composition", benchmark={"common_seats": 1}), "benchmark common_seats"),
        (rule_file("board_composition", benchmark={"multiple": 1.0}), "Extra inputs"),
        (rule_file("founder_vesting"), "Input should be"),
    ],
)
def test_rule_file_rejects(data, message):
    with pytest.raises(ValidationError, match=message):
        RuleFile.model_validate(data)


def test_rules_file_must_hold_its_own_clause_type(tmp_path, monkeypatch):
    rules_for.cache_clear()
    monkeypatch.setattr("tarot.slice.rules.RULES_DIR", tmp_path)
    (tmp_path / "anti_dilution.yaml").write_text((RULES_DIR / "board_composition.yaml").read_text())
    try:
        with pytest.raises(RuleError, match="anti_dilution.yaml holds board_composition rules"):
            rules_for(AD)
    finally:
        rules_for.cache_clear()


@pytest.mark.parametrize(
    "extracted",
    [anti_dilution(RATCHET, True), board(3, 1, 0), clause(AD, Status.missing_evidence)],
)
def test_clause_round_trips_through_json(extracted):
    assert ExtractedClause.model_validate_json(extracted.model_dump_json()) == extracted


def test_a_seat_conflict_keeps_whole_numbers_through_json():
    extracted = conflicting(BC, "investor_seats", 2, 3)
    again = ExtractedClause.model_validate_json(extracted.model_dump_json())
    assert [value for value, _ in again.conflicts[0].pairs] == [2, 3]
    assert all(type(value) is int for value, _ in again.conflicts[0].pairs)


def test_an_empty_clause_gets_the_attributes_of_its_type():
    assert type(clause(AD, Status.missing_evidence).attributes) is AntiDilutionAttributes
    assert type(clause(BC, Status.missing_evidence).attributes) is BoardCompositionAttributes


@pytest.mark.parametrize(
    ("clause_type", "attributes", "message"),
    [
        (AD, {"multiple": 2.0}, "Extra inputs"),
        (AD, LiquidationPreferenceAttributes(multiple=2.0), "needs AntiDilutionAttributes"),
        (BC, AntiDilutionAttributes(method=BROAD), "needs BoardCompositionAttributes"),
        (BC, {"investor_seats": 2.0}, "valid integer"),
        (BC, {"investor_seats": True}, "valid integer"),
        (BC, {"investor_seats": -1}, "greater than or equal to 0"),
        (
            BC,
            {"investor_seats": 0, "common_seats": 0, "independent_seats": 0},
            "at least one seat",
        ),
        (AD, {"pay_to_play": "yes"}, "valid boolean"),
        (AD, {"method": "half_ratchet"}, "Input should be"),
    ],
)
def test_attributes_that_do_not_fit_the_clause_type_are_rejected(clause_type, attributes, message):
    with pytest.raises(ValidationError, match=message):
        ExtractedClause(
            document_id="d",
            clause_id="d/1",
            clause_type=clause_type,
            status=Status.needs_review,
            attributes=attributes,
        )


def test_conflict_values_must_fit_the_clause_type():
    with pytest.raises(ValidationError, match="Input should be"):
        conflicting(AD, "method", "full_ratchet", "half_ratchet")


def test_liquidation_terms_of_another_type_are_refused():
    with pytest.raises(ValueError, match="is anti_dilution, not liquidation_preference"):
        anti_dilution(BROAD, False).liquidation_terms()


@pytest.mark.parametrize(
    ("extracted", "gold"),
    [
        (anti_dilution(RATCHET, True), AntiDilution(method=RATCHET, pay_to_play=True)),
        (
            board(3, 1, 0),
            BoardComposition(investor_seats=3, common_seats=1, independent_seats=0),
        ),
        (anti_dilution(RATCHET, None), None),
        (board(3, None, 0), None),
        (anti_dilution(RATCHET, True, Status.needs_review), None),
        (board(3, 1, 0, Status.needs_review), None),
    ],
)
def test_to_gold(extracted, gold):
    assert to_gold(extracted, sole_series=True) == gold


AD_CLAUSE = (
    "The Series A conversion price is subject to broad-based weighted average adjustment. "
    "No pay-to-play applies."
)
BOARD_CLAUSE = (
    "The Board shall have five members: two elected by the holders of Series A Preferred, "
    "two elected by the holders of Common Stock and one independent director."
)


def quoted(value, quote):
    return {"value": value, "quote": quote}


def extract(clause_type, block, *replies):
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        reply = replies[min(len(requests), len(replies)) - 1]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})

    client = LlmClient(httpx.Client(transport=httpx.MockTransport(handler)))
    span = ClauseSpan(start=0, end=len(block), chunk_id="c1")
    extracted = extract_span(
        block, span, document_id="d", clause_id="d/x", client=client, clause_type=clause_type
    )
    return extracted, requests


AD_REPLY = {
    "method": quoted("broad_based_weighted_average", "broad-based weighted average"),
    "pay_to_play": quoted(False, "No pay-to-play"),
}
BOARD_REPLY = {
    "investor_seats": quoted(2, "two elected by the holders of Series A Preferred"),
    "common_seats": quoted(2, "two elected by the holders of Common Stock"),
    "independent_seats": quoted(1, "one independent director"),
}


def test_anti_dilution_is_extracted_with_its_own_schema_and_prompt():
    extracted, requests = extract(AD, AD_CLAUSE, AD_REPLY)

    assert extracted.status is Status.ok
    assert extracted.clause_type is AD
    assert extracted.attributes == AntiDilutionAttributes(method=BROAD, pay_to_play=False)
    assert all(item.is_verbatim(AD_CLAUSE) for item in extracted.evidence.values())
    (request,) = requests
    schema = request["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == {"series", "method", "pay_to_play"}
    system = request["messages"][0]["content"]
    assert system.startswith("Extract the anti-dilution protection stated in the <span-")
    assert "liquidation" not in system


def test_board_is_extracted_with_whole_seat_counts():
    extracted, requests = extract(BC, BOARD_CLAUSE, BOARD_REPLY)

    assert extracted.status is Status.ok
    assert extracted.attributes == BoardCompositionAttributes(
        investor_seats=2, common_seats=2, independent_seats=1
    )
    schema = requests[0]["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == {
        "series",
        "investor_seats",
        "common_seats",
        "independent_seats",
    }
    assert schema["properties"]["investor_seats"]["properties"]["value"]["type"] == "integer"


@pytest.mark.parametrize(
    ("clause_type", "block", "name", "reply", "reason"),
    [
        (AD, AD_CLAUSE, "method", quoted("full_ratchet", "broad-based"), "a different value"),
        (
            AD,
            AD_CLAUSE,
            "method",
            quoted("broad_based_weighted_average", "weighted average"),
            "a different value",
        ),
        (AD, AD_CLAUSE, "pay_to_play", quoted(True, "No pay-to-play"), "a different value"),
        (
            AD,
            "The conversion price is not adjusted on a full ratchet basis.",
            "method",
            quoted("full_ratchet", "not adjusted on a full ratchet basis"),
            "a different value",
        ),
        (
            BC,
            "Holders of Series A Preferred elect two directors.",
            "investor_seats",
            quoted(3, "Series A Preferred elect two directors"),
            "number of seats",
        ),
        (
            BC,
            "Holders of Series A Preferred elect two directors.",
            "investor_seats",
            quoted(3, "two directors"),
            "who elects these seats",
        ),
        (
            BC,
            BOARD_CLAUSE,
            "investor_seats",
            quoted(2, "two elected by the holders of Common Stock"),
            "who elects these seats",
        ),
        (
            BC,
            "Holders of Series A Preferred elect up to two directors.",
            "investor_seats",
            quoted(2, "Series A Preferred elect up to two directors"),
            "number of seats",
        ),
        (
            BC,
            "Holders of Series A Preferred elect two or three directors.",
            "investor_seats",
            quoted(2, "Series A Preferred elect two or three directors"),
            "number of seats",
        ),
    ],
)
def test_a_quote_that_does_not_state_its_value_needs_review(
    clause_type, block, name, reply, reason
):
    extracted, requests = extract(clause_type, block, {name: reply})

    assert extracted.status is Status.needs_review
    assert name not in extracted.evidence
    assert len(requests) == 2
    assert reason in requests[1]["messages"][-1]["content"]


@pytest.mark.parametrize(
    ("clause_type", "name", "value", "quote", "block"),
    [
        (
            AD,
            "method",
            "full_ratchet",
            "full ratchet",
            "In lieu of {} protection, a formula is used.",
        ),
        (AD, "method", "full_ratchet", "full ratchet", "The holders waive any {} adjustment."),
        (AD, "method", "full_ratchet", "full ratchet", "The {} protection is hereby removed."),
        (AD, "method", "full_ratchet", "full ratchet", "First {}, then broad-based protection."),
        (AD, "method", "none", "no anti-dilution adjustment", "There is {} for employee options."),
        (
            AD,
            "method",
            "none",
            "no anti-dilution adjustment",
            "There is {} unless the price falls.",
        ),
        (AD, "pay_to_play", True, "pay-to-play", "The company may later add a {} provision."),
        (AD, "pay_to_play", True, "pay-to-play", "Holders are exempt from any {} provision."),
        (BC, "investor_seats", 2, "Preferred Stock may remove two directors", "Holders of {}."),
        (BC, "investor_seats", 2, "Preferred elect two additional directors", "Holders of {}."),
        (BC, "investor_seats", 2, "Preferred elect two directors", "If a default occurs, the {}."),
        (BC, "investor_seats", 2, "two directors approved by the Preferred", "Common elects {}."),
        (BC, "common_seats", 2, "Common Stock have two votes per share", "Holders of {}."),
        (BC, "common_seats", 2, "Common elect two members", "The Preferred and the {}."),
        (BC, "common_seats", 2, "Common elect two members", "The {} together with the Preferred."),
        (BC, "independent_seats", 0, "no independent director", "There is {} who is an employee."),
        (BC, "independent_seats", 1, "one independent accountant", "The board hires {}."),
    ],
)
def test_a_limited_or_misplaced_statement_needs_review(clause_type, name, value, quote, block):
    extracted, _ = extract(clause_type, block.format(quote), {name: quoted(value, quote)})

    assert extracted.status is Status.needs_review
    assert extracted.evidence == {}


REAL_STYLE = (
    "The holders of Series A Preferred, voting as a separate class, shall be entitled to elect two "
    "(2) members of the Board of Directors at each meeting or pursuant to each consent of the "
    "stockholders, and to remove from office such directors and to fill any vacancy caused by the "
    "resignation, death or removal of such directors."
)
SERIES_A_SEATS = quoted(
    2, "Series A Preferred, voting as a separate class, shall be entitled to elect two (2) members"
)


def test_removal_and_consent_terms_do_not_hide_a_clear_seat_count():
    extracted, _ = extract(BC, REAL_STYLE, {"investor_seats": SERIES_A_SEATS})

    assert extracted.status is Status.ok
    assert extracted.attributes.investor_seats == 2


@pytest.mark.parametrize(
    "other",
    [
        "The holders of Series B Preferred shall be entitled to elect one member.",
        "One director shall be elected by the holders of Series B Preferred.",
    ],
)
@pytest.mark.parametrize("first", [True, False])
def test_seats_of_a_second_series_are_never_left_out_silently(other, first):
    block = f"{other} {REAL_STYLE}" if first else f"{REAL_STYLE} {other}"
    extracted, requests = extract(BC, block, {"investor_seats": SERIES_A_SEATS})

    assert extracted.status is Status.needs_review
    assert extracted.attributes.investor_seats is None
    assert "seats in more than one place" in requests[1]["messages"][-1]["content"]


@pytest.mark.parametrize(
    ("block", "reply", "seats"),
    [
        (
            "The holders of the Series A Preferred elect one (1) director.",
            {"investor_seats": quoted(1, "Series A Preferred elect one (1) director")},
            {"investor_seats": 1},
        ),
        (
            "There shall be no independent directors.",
            {"independent_seats": quoted(0, "no independent directors")},
            {"independent_seats": 0},
        ),
    ],
)
def test_seat_count_wordings_that_are_clear(block, reply, seats):
    extracted, _ = extract(BC, block, reply)
    assert extracted.status is Status.ok
    assert extracted.attributes.model_dump(exclude_none=True) == seats


def test_a_board_without_seats_needs_review_and_keeps_no_values():
    block = "There shall be no Series A directors, no common directors and no independent members."
    reply = {
        "investor_seats": quoted(0, "no Series A directors"),
        "common_seats": quoted(0, "no common directors"),
        "independent_seats": quoted(0, "no independent members"),
    }
    extracted, requests = extract(BC, block, reply)

    assert extracted.status is Status.needs_review
    assert extracted.evidence == {}
    assert "the values contradict each other" in requests[1]["messages"][-1]["content"]


LIQUIDATION = "Section 4.1 Liquidation Preference. Series A Preferred receives one times its price."
ANTI_DILUTION = "Section 4.4 Anti-Dilution. " + AD_CLAUSE
BOARD = "Section 4.6 Election of Directors. " + BOARD_CLAUSE
VOTING = "Section 4.9 Voting. Each share has one vote on every matter."


def locate(tmp_path, clause_type, replies, *sections):
    document = IndexedDocument(tmp_path, *sections)
    asked = []

    def handler(request):
        block = json.loads(request.content)["messages"][1]["content"]
        asked.append(block)
        reply = next((r for marker, r in replies.items() if marker in block), {})
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})

    found = extract_document(
        document.text,
        document.chunks,
        document_id="d",
        client=LlmClient(httpx.Client(transport=httpx.MockTransport(handler))),
        qdrant=document.qdrant,
        embed=document._embed,
        variant=VARIANT,
        clause_type=clause_type,
    )
    return found, asked


@pytest.mark.parametrize(
    ("clause_type", "reply", "section"),
    [(AD, AD_REPLY, "Section 4.4 Anti-Dilution."), (BC, BOARD_REPLY, "Section 4.6 Election")],
)
def test_each_type_reads_only_the_sections_under_its_own_heading(
    tmp_path, clause_type, reply, section
):
    sections = (LIQUIDATION, ANTI_DILUTION, BOARD, VOTING)
    (found,), asked = locate(tmp_path, clause_type, {section: reply}, *sections)

    assert found.clause_type is clause_type
    assert found.clause_id == f"d/{clause_type}/1"
    assert found.status is Status.ok
    assert len(asked) == 1 and section in asked[0]


@pytest.mark.parametrize("clause_type", [AD, BC])
def test_a_type_that_the_filing_never_states_is_missing_evidence(tmp_path, clause_type):
    (found,), _ = locate(tmp_path, clause_type, {}, LIQUIDATION, VOTING)

    assert found.status is Status.missing_evidence
    assert found.clause_type is clause_type
    assert type(found.attributes) is type(rules_for(clause_type).benchmark)


def test_two_sections_that_disagree_on_seats_are_a_conflict(tmp_path):
    other = "Section 4.7 Board of Directors. Holders of Series A Preferred elect three directors."
    replies = {
        "Section 4.6 Election": BOARD_REPLY,
        "Section 4.7 Board": {
            "investor_seats": quoted(3, "Series A Preferred elect three directors")
        },
    }
    (found,), _ = locate(tmp_path, BC, replies, BOARD, other)

    assert found.status is Status.conflict_detected
    (conflict,) = found.conflicts
    assert conflict.attribute == "investor_seats"
    assert [value for value, _ in conflict.pairs] == [2, 3]
    assert found.attributes.investor_seats is None
    assert found.attributes.common_seats == 2
