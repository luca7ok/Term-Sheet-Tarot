import json

import pytest
from pydantic import ValidationError
from test_rules_control import clause, conflicting, extract, locate, quoted, rule_file

from tarot.ontology.clauses import (
    BENCHMARK,
    ClauseType,
    DragAlong,
    DragHolder,
    ProtectiveProvisions,
    VetoMatter,
    VotingThreshold,
)
from tarot.schemas.extraction import ATTRIBUTES, DragAlongAttributes, ExtractedClause, to_gold
from tarot.schemas.status import Status
from tarot.slice.rules import REQUIRED, RULES_DIR, RuleError, RuleFile, rules_for, score_clause

DA = ClauseType.drag_along
PP = ClauseType.protective_provisions
ALL_HOLDERS = frozenset(DragHolder)
PREFERRED = frozenset({DragHolder.preferred_majority})
ALL_MATTERS = frozenset(VetoMatter)
MAJORITY, SUPER = VotingThreshold.majority, VotingThreshold.supermajority


def drag(holders, carve_outs, status=Status.ok):
    return clause(DA, status, trigger_holders=holders, founder_carve_outs=carve_outs)


def protective(matters, threshold, status=Status.ok):
    return clause(PP, status, veto_matters=matters, voting_threshold=threshold)


@pytest.mark.parametrize("clause_type", [DA, PP])
def test_files_load_as_drafts_with_the_ontology_benchmark(clause_type):
    first_line = (RULES_DIR / f"{clause_type.value}.yaml").read_text().splitlines()[0]
    assert first_line == "# Draft weights, to be calibrated in E8 (Week 12)."
    rules = rules_for(clause_type)
    assert rules.version == "0.1-draft"
    expected = BENCHMARK[clause_type].model_dump(exclude={"clause_type"})
    assert rules.benchmark.model_dump() == expected


@pytest.mark.parametrize(
    ("holders", "carve_outs", "score", "deviations", "worse"),
    [
        (ALL_HOLDERS, False, 20, (), False),
        (PREFERRED, False, 50, ("trigger_holders",), True),
        (PREFERRED, True, 40, ("trigger_holders", "founder_carve_outs"), True),
        (ALL_HOLDERS, True, 10, ("founder_carve_outs",), False),
        (ALL_HOLDERS - {DragHolder.board}, False, 30, ("trigger_holders",), True),
        (ALL_HOLDERS - {DragHolder.common_majority}, False, 40, ("trigger_holders",), True),
        (ALL_HOLDERS - PREFERRED, False, 20, ("trigger_holders",), False),
    ],
)
def test_drag_along_scores(holders, carve_outs, score, deviations, worse):
    result = score_clause(drag(holders, carve_outs), rules_for(DA))
    assert (result.score, result.deviations) == (score, deviations)
    assert result.worse_than_benchmark is worse
    assert result.rules_version == "0.1-draft"


@pytest.mark.parametrize(
    ("matters", "threshold", "score", "deviations", "worse"),
    [
        (ALL_MATTERS, MAJORITY, 20, (), False),
        (ALL_MATTERS, SUPER, 30, ("voting_threshold",), True),
        (frozenset(), MAJORITY, 5, ("veto_matters",), False),
        (ALL_MATTERS - {VetoMatter.liquidation_or_sale}, MAJORITY, 10, ("veto_matters",), False),
        (ALL_MATTERS - {VetoMatter.debt_above_threshold}, MAJORITY, 15, ("veto_matters",), False),
    ],
)
def test_protective_provisions_scores(matters, threshold, score, deviations, worse):
    result = score_clause(protective(matters, threshold), rules_for(PP))
    assert (result.score, result.deviations) == (score, deviations)
    assert result.worse_than_benchmark is worse
    assert result.rules_version == "0.1-draft"


@pytest.mark.parametrize(
    ("extracted", "name"),
    [
        (drag(None, False), "trigger_holders"),
        (drag(ALL_HOLDERS, None), "founder_carve_outs"),
        (protective(None, MAJORITY), "veto_matters"),
        (protective(ALL_MATTERS, None), "voting_threshold"),
    ],
)
def test_a_null_value_is_refused(extracted, name):
    with pytest.raises(RuleError, match=f"cannot score a clause with null {name}"):
        score_clause(extracted, rules_for(extracted.clause_type))


@pytest.mark.parametrize(
    ("extracted", "status"),
    [
        (clause(DA, Status.missing_evidence), "missing_evidence"),
        (conflicting(DA, "trigger_holders", ["board"], ["common_majority"]), "conflict_detected"),
        (drag(ALL_HOLDERS, False, Status.needs_review), "needs_review"),
        (clause(PP, Status.missing_evidence), "missing_evidence"),
        (conflicting(PP, "veto_matters", ["dividends"], ["redemption"]), "conflict_detected"),
        (protective(ALL_MATTERS, MAJORITY, Status.needs_review), "needs_review"),
    ],
)
def test_a_clause_that_is_not_ok_gets_no_score(extracted, status):
    with pytest.raises(RuleError, match=f"cannot score a clause with status '{status}'"):
        score_clause(extracted, rules_for(extracted.clause_type))


def test_an_empty_set_of_trigger_holders_is_rejected():
    with pytest.raises(ValidationError, match="at least 1 item"):
        DragAlongAttributes(trigger_holders=[])


@pytest.mark.parametrize(
    ("clause_type", "condition", "message"),
    [
        ("drag_along", "'nobody' in trigger_holders", "cannot compare"),
        ("drag_along", "trigger_holders in 'board'", "not allowed in a condition"),
        ("drag_along", "'board' in ['board']", "not allowed in a condition"),
        ("drag_along", "founder_carve_outs in trigger_holders", "not allowed in a condition"),
        ("drag_along", "'board' in founder_carve_outs", "not allowed in a condition"),
        ("drag_along", "'board' in true", "not allowed in a condition"),
        ("drag_along", "1 in trigger_holders", "not allowed in a condition"),
        ("drag_along", "trigger_holders == 'board'", "cannot compare"),
        ("drag_along", "trigger_holders == trigger_holders", "cannot compare"),
        ("drag_along", "trigger_holders", "is not true or false"),
        ("protective_provisions", "'majority' in voting_threshold", "not allowed in a condition"),
    ],
)
def test_membership_conditions_that_are_rejected(clause_type, condition, message):
    with pytest.raises(ValidationError, match=message):
        RuleFile.model_validate(rule_file(clause_type, condition))


@pytest.mark.parametrize("operator", ["in", "not in"])
def test_looking_inside_a_null_set_raises(operator, monkeypatch):
    monkeypatch.setitem(REQUIRED, DA, ())
    rules = RuleFile.model_validate(rule_file("drag_along", f"'board' {operator} trigger_holders"))
    with pytest.raises(RuleError, match="looks inside a null value"):
        score_clause(drag(None, False), rules)


def test_sets_are_written_in_one_order_and_read_back():
    extracted = protective(ALL_MATTERS, MAJORITY)
    written = extracted.model_dump_json()
    assert json.loads(written)["attributes"]["veto_matters"] == sorted(ALL_MATTERS)
    assert ExtractedClause.model_validate_json(written) == extracted
    conflict = conflicting(PP, "veto_matters", ["redemption", "dividends"], ["dividends"])
    written = conflict.model_dump_json()
    pairs = json.loads(written)["conflicts"][0]["pairs"]
    assert [value for value, _ in pairs] == [["dividends", "redemption"], ["dividends"]]
    assert ExtractedClause.model_validate_json(written) == conflict


def test_gold_records():
    assert to_gold(drag(PREFERRED, True), sole_series=True) == DragAlong(
        trigger_holders=PREFERRED, founder_carve_outs=True
    )
    assert to_gold(protective(frozenset(), SUPER), sole_series=True) == ProtectiveProvisions(
        veto_matters=frozenset(), voting_threshold=SUPER
    )
    assert to_gold(drag(PREFERRED, None), sole_series=True) is None
    assert to_gold(protective(None, SUPER), sole_series=True) is None


DRAG = (
    "If the Board, the holders of a majority of the Preferred Stock and the holders of a majority "
    "of the Common Stock approve a sale of the Company, each holder shall sell its shares. "
    "The Founders are also bound by this Section."
)
DRAG_REPLY = {
    "trigger_holders": quoted(
        ["common_majority", "board", "preferred_majority"],
        "the Board, the holders of a majority of the Preferred Stock and the holders of a "
        "majority of the Common Stock approve",
    ),
    "founder_carve_outs": quoted(False, "The Founders are also bound"),
}
VETO_LIST = (
    "(i) amend its Certificate of Incorporation; (ii) issue any stock senior to the Preferred "
    "Stock; (iii) change the number of directors; (iv) pay any dividend; (v) sell substantially "
    "all of its assets; (vi) incur indebtedness above $100,000; or (vii) redeem any shares"
)
PROTECTIVE = (
    "Without the consent of the holders of a majority of the Preferred Stock, the Company shall "
    f"not {VETO_LIST}."
)
PROTECTIVE_REPLY = {
    "veto_matters": quoted(list(VetoMatter), VETO_LIST),
    "voting_threshold": quoted("majority", "holders of a majority of the Preferred Stock"),
}


@pytest.mark.parametrize(
    ("clause_type", "block", "reply"),
    [(DA, DRAG, DRAG_REPLY), (PP, PROTECTIVE, PROTECTIVE_REPLY)],
)
def test_the_benchmark_clause_is_extracted_and_scores_20(clause_type, block, reply):
    extracted, requests = extract(clause_type, block, reply)

    assert extracted.status is Status.ok
    assert all(item.is_verbatim(block) for item in extracted.evidence.values())
    result = score_clause(extracted, rules_for(clause_type))
    assert (result.score, result.deviations) == (20, ())
    schema = requests[0]["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == {"series", *reply}


@pytest.mark.parametrize("clause_type", list(ATTRIBUTES))
def test_no_reply_schema_uses_a_keyword_that_the_model_server_refuses(clause_type):
    _, requests = extract(clause_type, "Nothing is stated here.", {})

    assert "uniqueItems" not in json.dumps(requests[0]["response_format"])


def veto(matters, quote, block):
    return PP, "veto_matters", matters, quote, block


def threshold(value, quote, block="The vote of {} is required."):
    return PP, "voting_threshold", value, quote, block


def trigger(holders, quote, block="{} a sale of the Company."):
    return DA, "trigger_holders", holders, quote, block


def carve(value, quote):
    return DA, "founder_carve_outs", value, quote, "{}."


CONSENT = "Without the consent of the Preferred holders the Company shall not {}."


@pytest.mark.parametrize(
    ("clause_type", "name", "value", "quote", "block"),
    [
        veto(["dividends", "redemption"], "pay any dividend", CONSENT),
        veto(["dividends"], "pay any dividend or redeem shares", CONSENT),
        veto(["redemption"], "reduce the redemption price", CONSENT),
        veto([], "pay any dividend", CONSENT),
        veto(["dividends"], "pay any dividend", "The Company may {} without the holders' consent."),
        veto(["dividends"], "pay any dividend", "The Company shall {} to holders each year."),
        veto(
            ["dividends"],
            "pay any dividend",
            "Without consent of the Series A Director it cannot {}.",
        ),
        threshold("supermajority", "a majority of the Preferred"),
        threshold("majority", "at least 60% of the Preferred"),
        threshold("majority", "at least 66 2/3% of the Preferred"),
        threshold("majority", "the Requisite Holders of the Preferred"),
        threshold("majority", "a majority of the Common Stock"),
        threshold("majority", "a majority, or two-thirds after 2026, of the Preferred"),
        trigger(["preferred_majority", "board"], "A majority of the Preferred Stock may approve"),
        trigger(["board"], "The Board and a majority of the Preferred Stock may approve"),
        trigger(
            ["board"],
            "The Board",
            "{} and the holders of a majority of the Preferred Stock may approve a sale.",
        ),
        trigger(["board"], "The Board", "Holders may sell without the approval of {}."),
        trigger(["board"], "The Board", "{} shall meet each month."),
        carve(False, "each holder shall sell its shares"),
        carve(False, "The Founders are not bound by this Section"),
        carve(True, "The Founders are also bound by this Section"),
        carve(True, "There is no exception for Founders"),
    ],
)
def test_a_quote_that_does_not_name_its_value_needs_review(clause_type, name, value, quote, block):
    extracted, requests = extract(clause_type, block.format(quote), {name: quoted(value, quote)})

    assert extracted.status is Status.needs_review
    assert extracted.evidence == {}
    assert len(requests) == 2


@pytest.mark.parametrize(
    ("clause_type", "name", "value", "quote", "block"),
    [
        threshold("majority", "at least 50% of the Preferred"),
        threshold("majority", "more than fifty percent (50%) of the Preferred"),
        threshold("supermajority", "at least 51% of the Preferred"),
        threshold("supermajority", "at least 66 2/3% of the Preferred"),
        threshold("supermajority", "two-thirds of the Preferred"),
        carve(True, "This Section shall not apply to the Founders"),
        carve(False, "There is no exception for Founders"),
        veto(
            ["amend_charter"],
            "by merger, consolidation or otherwise amend its charter",
            CONSENT,
        ),
    ],
)
def test_clear_wordings_are_accepted(clause_type, name, value, quote, block):
    extracted, _ = extract(clause_type, block.format(quote), {name: quoted(value, quote)})

    assert extracted.status is Status.ok
    assert set(extracted.evidence) == {name}


FIRST = "Section 6.1 Protective Provisions. " + PROTECTIVE
SECOND = "Section 6.2 Protective Provisions of the Preferred. " + PROTECTIVE


@pytest.mark.parametrize(
    ("other", "status"),
    [
        (list(reversed(VetoMatter)), Status.ok),
        (["dividends"], Status.conflict_detected),
    ],
)
def test_order_is_no_conflict_but_a_different_set_is(tmp_path, other, status):
    quote = VETO_LIST if len(other) > 1 else "pay any dividend"
    second = SECOND.replace(VETO_LIST, quote)
    replies = {
        "Section 6.1": {"veto_matters": quoted(list(VetoMatter), VETO_LIST)},
        "Section 6.2": {"veto_matters": quoted(other, quote)},
    }
    (found,), _ = locate(tmp_path, PP, replies, FIRST, second)

    assert found.status is status
    if status is Status.conflict_detected:
        (conflict,) = found.conflicts
        assert [value for value, _ in conflict.pairs] == [ALL_MATTERS, frozenset(other)]
    else:
        assert found.attributes.veto_matters == ALL_MATTERS


@pytest.mark.parametrize("clause_type", [DA, PP])
def test_a_type_the_filing_never_states_is_missing_evidence(tmp_path, clause_type):
    (found,), _ = locate(tmp_path, clause_type, {}, "Section 4.9 Voting. One vote per share.")
    assert (found.status, found.clause_type) == (Status.missing_evidence, clause_type)
