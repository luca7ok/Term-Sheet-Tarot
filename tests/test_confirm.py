import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError
from test_mcp_server import call, refusal, session, trace_bytes
from test_ocr_pages import scanned
from test_slice import FilingWithFakeModel, quoted

from tarot import traces
from tarot.ingest.chunk import chunk
from tarot.ingest.ocr import review_ocr_numbers
from tarot.ingest.second_reader import PageReading, compare_ocr_numbers
from tarot.ontology.clauses import ClauseType
from tarot.schemas import Span, Status, TraceRecord, sha256_hex
from tarot.schemas.extraction import ClauseSpan, ExtractedClause, held_for_review
from tarot.schemas.reading import AttributeSource, Claim, Paragraph, RuleSource
from tarot.schemas.status import AttributeConflict
from tarot.slice.__main__ import _lines
from tarot.slice.confirm import ChoiceRejected, settle
from tarot.slice.explain import build_fact_sheet, render_template
from tarot.slice.locate import _merge, extract_document
from tarot.slice.rules import rules_for, score_clause
from tarot.slice.run import ClauseReading
from tarot.slice.verify import verify_paragraph

LP1 = "d/liquidation_preference/1"
ONE = (
    "Section 4.1 Liquidation. Series A Preferred Stock receives one times the original issue "
    "price and does not participate."
)
HALF = (
    "Section 4.2 Liquidation Preference. Series A Preferred Stock receives 1.5 times the original "
    "issue price and does not participate."
)
CONFLICT_REPLIES = {
    "Section 4.1": {
        "series": "Series A",
        "multiple": quoted(1, "one times the original issue price"),
        "participating": quoted(False, "does not participate"),
    },
    "Section 4.2": {
        "series": "Series A",
        "multiple": quoted(1.5, "1.5 times the original issue price"),
        "participating": quoted(False, "does not participate"),
    },
}
HANDLES = {"document_id": "d", "run_id": "r1", "clause_id": LP1}


def filing_with(tmp_path, replies, *sections):
    filing = FilingWithFakeModel(tmp_path, replies, *sections)
    filing.run()
    return filing


@pytest.fixture
def conflict(tmp_path):
    return filing_with(tmp_path, CONFLICT_REPLIES, ONE, HALF)


def confirm(filing, attribute, value):
    result = call(filing.deps, "confirm_value", **HANDLES, attribute=attribute, value=value)
    assert not result.is_error, result.content
    return result.structured_content


def test_a_value_from_the_document_keeps_its_quote_and_is_scored(conflict):
    before = trace_bytes(conflict)

    result = confirm(conflict, "multiple", 1.5)

    assert result["status"] == "ok"
    assert result["result"]["score"] == 35
    clause = result["clause"]
    assert clause["evidence"]["multiple"]["quote"] == "1.5 times the original issue price"
    assert clause["user_confirmed"] == ["multiple"]
    assert "user_supplied" not in clause
    after = trace_bytes(conflict)
    assert after.startswith(before) and after.count(b"\n") == before.count(b"\n") + 1
    record = traces.read("r1", conflict.runs)[-1]
    assert (record.step, record.clause_id) == ("confirm_value", LP1)
    assert record.input == HANDLES | {"attribute": "multiple", "value": 1.5}


def test_a_typed_value_is_scored_without_a_quote(conflict):
    result = confirm(conflict, "multiple", 2)

    assert result["status"] == "ok"
    assert result["result"]["score"] == 50
    assert result["clause"]["user_supplied"] == ["multiple"]
    assert "multiple" not in result["clause"]["evidence"]


def test_other_tools_use_the_confirmed_clause(conflict):
    assert call(conflict.deps, "score_clause", **HANDLES).structured_content["result"] is None
    confirm(conflict, "multiple", 1.5)

    scored = call(conflict.deps, "score_clause", **HANDLES).structured_content
    assert (scored["status"], scored["reason"], scored["result"]["score"]) == ("ok", None, 35)
    deal = {"exit_value": "10000000", "invested": "2000000", "ownership": "0.2"}
    paid = call(conflict.deps, "simulate_payout", **HANDLES, **deal).structured_content
    assert Decimal(paid["result"]["payouts"]["Series A"]) == 3_000_000
    run = {"document_id": "d", "run_id": "r1"}
    graph = call(conflict.deps, "query_graph", **run).structured_content
    assert graph["not_checked"] == [LP1]
    confirm(conflict, "seniority", "senior_to_common")
    graph = call(conflict.deps, "query_graph", **run).structured_content
    assert graph["not_checked"] == []


def test_the_last_choice_counts_and_both_are_traced(conflict):
    assert confirm(conflict, "multiple", 1.5)["result"]["score"] == 35
    result = confirm(conflict, "multiple", 1)

    assert result["result"]["score"] == 20
    assert result["clause"]["evidence"]["multiple"]["quote"].startswith("one times")
    choices = [r for r in traces.read("r1", conflict.runs) if r.step == "confirm_value"]
    assert [r.input["value"] for r in choices] == [1.5, 1]


def test_a_new_extraction_forgets_older_choices(conflict):
    confirm(conflict, "multiple", 1.5)
    conflict.run()
    result = call(conflict.deps, "score_clause", **HANDLES).structured_content
    assert result["status"] == "conflict_detected"


def test_one_of_two_conflicts_confirmed_is_still_a_conflict(tmp_path):
    replies = json.loads(json.dumps(CONFLICT_REPLIES))
    replies["Section 4.2"]["participating"] = quoted(True, "participates with the common")
    half = HALF.replace("does not participate", "participates with the common")
    filing = filing_with(tmp_path, replies, ONE, half)

    first = confirm(filing, "multiple", 1.5)
    assert (first["status"], first["result"]) == ("conflict_detected", None)
    assert [c["attribute"] for c in first["clause"]["conflicts"]] == ["participating"]
    second = confirm(filing, "participating", True)
    assert (second["status"], second["result"]["score"]) == ("ok", 55)


@pytest.mark.parametrize(
    ("changed", "message"),
    [
        ({"attribute": "colour"}, "has no such attribute"),
        ({"value": "two"}, "multiple: "),
        ({"value": True}, "multiple: "),
        ({"value": -1}, "multiple: "),
        ({"value": None}, "cannot be left out"),
        ({"value": ["a"]}, "multiple: "),
        ({"attribute": "participating", "value": True}, "participating is not in doubt"),
        (
            {"attribute": "participation_cap_multiple", "value": 3},
            "not allowed when not participating",
        ),
        ({"run_id": "r2"}, "unknown run_id 'r2'"),
        ({"clause_id": "x"}, "unknown clause_id 'x'"),
    ],
)
def test_a_refused_choice_logs_nothing(conflict, changed, message):
    before = trace_bytes(conflict)
    arguments = HANDLES | {"attribute": "multiple", "value": 1.5} | changed

    assert message in refusal(conflict.deps, "confirm_value", **arguments)
    assert trace_bytes(conflict) == before


def test_a_clause_that_was_never_in_doubt_cannot_be_changed(tmp_path):
    filing = filing_with(tmp_path, CONFLICT_REPLIES, ONE)
    before = trace_bytes(filing)
    text = refusal(filing.deps, "confirm_value", **HANDLES, attribute="multiple", value=2)
    assert "already ok" in text
    assert trace_bytes(filing) == before


def test_a_missing_clause_can_be_filled_in_step_by_step(tmp_path):
    filing = filing_with(tmp_path, {}, ONE)

    first = confirm(filing, "multiple", 2)
    assert (first["status"], first["result"]) == ("missing_evidence", None)
    second = confirm(filing, "participating", False)
    assert (second["status"], second["result"]["score"]) == ("ok", 50)
    assert second["clause"]["user_supplied"] == ["multiple", "participating"]
    assert second["clause"]["evidence"] == {}


def test_a_rejected_cap_must_be_settled_before_the_clause_is_scored(tmp_path):
    block = (
        "Section 4.1 Liquidation. Series A receives one times the original issue price, then "
        "participates with the common up to three times the original issue price."
    )
    reply = {
        "series": "Series A",
        "multiple": quoted(2, "one times the original issue price"),
        "participating": quoted(True, "participates with the common"),
        "participation_cap_multiple": quoted(4, "up to three times the original issue price"),
    }
    filing = filing_with(tmp_path, {"Section 4.1": reply}, block)

    first = confirm(filing, "multiple", 1)
    assert (first["status"], first["result"]) == ("needs_review", None)
    assert first["clause"]["to_review"] == ["participation_cap_multiple"]
    capped = confirm(filing, "participation_cap_multiple", 3)
    assert capped["status"] == "ok"
    uncapped = confirm(filing, "participation_cap_multiple", None)
    assert uncapped["status"] == "ok"
    assert "participation_cap_multiple" not in uncapped["clause"]["user_supplied"]


def test_a_corrupt_choice_in_the_trace_is_refused(conflict):
    confirm(conflict, "multiple", 1.5)
    path = conflict.runs / "r1" / "trace.jsonl"
    *lines, last = path.read_text().splitlines()
    record = json.loads(last)
    del record["input"]["attribute"]
    path.write_text("\n".join([*lines, json.dumps(record)]) + "\n")
    assert "are not valid" in refusal(conflict.deps, "score_clause", **HANDLES)


def test_a_board_seat_conflict_is_settled_and_scored():
    text = "two directors. three directors."
    pairs = ((2, Span(start=0, end=13)), (3, Span(start=15, end=30)))
    board = ExtractedClause(
        document_id="d",
        clause_id="d/b/1",
        clause_type=ClauseType.board_composition,
        status=Status.conflict_detected,
        spans=(ClauseSpan(start=0, end=len(text), chunk_id="c"),),
        conflicts=(AttributeConflict(attribute="investor_seats", pairs=pairs),),
    )
    first = settle(board, [("investor_seats", 3)], text)
    assert first.status is Status.needs_review
    assert first.to_review == ("common_seats", "independent_seats")
    assert first.evidence["investor_seats"].quote == "three directors"
    done = settle(
        board, [("investor_seats", 3), ("common_seats", 1), ("independent_seats", 0)], text
    )
    assert done.status is Status.ok
    assert score_clause(done, rules_for(done.clause_type)).score == 55


def held(**fields):
    evidence = {"multiple": {"quote": "one x", "span": {"start": 0, "end": 5}}}
    spans = [{"start": 0, "end": 9, "chunk_id": "c"}]
    data = {"document_id": "d", "clause_id": "c", "status": "needs_review", "spans": spans}
    data |= {"attributes": {"multiple": 1.0}, "evidence": evidence}
    return ExtractedClause.model_validate(data | fields)


def test_a_record_that_does_not_name_its_doubts_needs_every_attribute():
    settled = settle(held(), [("multiple", 1), ("participating", False)], "one x and")
    assert settled.status is Status.needs_review
    assert settled.to_review == (
        "dividends_included",
        "original_issue_price",
        "participation_cap_multiple",
        "seniority",
    )


def test_the_series_can_be_named_and_must_be_text():
    clause = held(to_review=["series"])
    choices = [("participating", False), ("series", "Series B")]
    settled = settle(clause, choices, "one x and")
    assert (settled.status, settled.series) == (Status.ok, "Series B")
    assert settled.user_supplied == ("participating", "series")
    with pytest.raises(ChoiceRejected, match="must be a name"):
        settle(clause, [("series", 3)], "one x and")


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"user_supplied": ["multiple"]}, "have no quote"),
        ({"user_supplied": ["participating"]}, "disagree on"),
        ({"user_confirmed": ["participating"]}, "keeps its quote"),
        ({"to_review": ["colour"]}, "unknown attributes to review"),
        ({"to_review": ["multiple"], "status": "ok"}, "allows no attributes to review"),
        ({"user_left_out": ["colour"]}, "unknown attributes left out"),
        ({"user_left_out": ["multiple"]}, "left out have a value"),
        ({"user_left_out": ["series"], "series": "Series A"}, "left out have a value"),
    ],
)
def test_a_clause_must_agree_with_its_own_origins(fields, message):
    with pytest.raises(ValidationError, match=message):
        held(**fields)


def test_the_reading_and_the_table_say_what_came_from_the_user():
    text = "one x and"
    clause = settle(held(to_review=["multiple"]), [("multiple", 1), ("participating", False)], text)
    sheet = build_fact_sheet(clause, score_clause(clause, rules_for(clause.clause_type)))
    paragraph = render_template(sheet)
    words = " ".join(claim.text for claim in paragraph.claims)

    assert "is 1x the original issue price, confirmed by you." in words
    assert "is non-participating, supplied by you." in words
    assert verify_paragraph(paragraph, sheet, text, lambda _: None).passed
    reading = ClauseReading(clause=clause, status=clause.status, sheet=sheet)
    assert "Terms: multiple=1.0 (confirmed by you), participating=False (supplied by you)" in (
        _lines(reading)
    )


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (", supplied by you", "", "does not say 'supplied by you'"),
        (", confirmed by you", "", "does not say 'confirmed by you'"),
        (", confirmed by you", ", supplied by you", "wrongly says 'supplied by you'"),
    ],
)
def test_the_critic_checks_who_supplied_a_value(old, new, message):
    text = "one x and"
    clause = settle(held(to_review=["multiple"]), [("multiple", 1), ("participating", False)], text)
    sheet = build_fact_sheet(clause, score_clause(clause, rules_for(clause.clause_type)))
    paragraph = render_template(sheet)
    claims = tuple(
        claim.model_copy(update={"text": claim.text.replace(old, new)})
        for claim in paragraph.claims
    )
    report = verify_paragraph(
        paragraph.model_copy(update={"claims": claims}), sheet, text, lambda _: None
    )
    assert not report.passed
    assert message in report.failures[0].message


def test_a_doubt_about_one_section_survives_a_conflict_about_another_value():
    first = held(status="ok")
    second = held(
        status="ok",
        attributes={"multiple": 2.0},
        evidence={"multiple": {"quote": "two x", "span": {"start": 9, "end": 14}}},
    )
    price = {"original_issue_price": {"quote": "$5", "span": {"start": 20, "end": 22}}}
    third = held(status="ok", attributes={"original_issue_price": 5.0}, evidence=price)
    merged = _merge([first, second, held_for_review(third, ["original_issue_price"])], "c")
    assert merged.status is Status.conflict_detected
    assert merged.to_review == ("original_issue_price",)

    settled = settle(merged, [("multiple", 1), ("participating", False)], "one x and two x")
    assert settled.status is Status.needs_review
    assert settled.to_review == ("original_issue_price",)
    done = settle(
        merged,
        [("multiple", 1), ("participating", False), ("original_issue_price", 5)],
        "one x and two x",
    )
    assert (done.status, done.user_confirmed) == (Status.ok, ("multiple", "original_issue_price"))


CAPPED = (
    "Section 4.1 Liquidation. Series A receives one times the original issue price, then "
    "participates with the common up to three times the original issue price."
)
CAPPED_REPLY = {
    "series": "Series A",
    "multiple": quoted(1, "one times the original issue price"),
    "participating": quoted(True, "participates with the common"),
    "participation_cap_multiple": quoted(3, "up to three times the original issue price"),
}
NOT_CAPPED = "Section 4.2 Liquidation Preference. Series A does not participate."
NOT_CAPPED_REPLY = {
    "series": "Series A",
    "participating": quoted(False, "does not participate"),
}
CAP = "participation_cap_multiple"


@pytest.fixture
def capped_or_not(tmp_path):
    replies = {"Section 4.1": CAPPED_REPLY, "Section 4.2": NOT_CAPPED_REPLY}
    return filing_with(tmp_path, replies, CAPPED, NOT_CAPPED)


def test_either_side_of_a_participation_conflict_can_be_chosen(capped_or_not):
    first = confirm(capped_or_not, "participating", False)
    assert (first["status"], first["clause"]["to_review"]) == ("needs_review", [CAP])
    assert first["clause"]["attributes"][CAP] is None

    refused = refusal(capped_or_not.deps, "confirm_value", **HANDLES, attribute=CAP, value=3)
    assert "not allowed when not participating" in refused
    second = confirm(capped_or_not, CAP, None)
    assert (second["status"], second["result"]["score"]) == ("ok", 20)
    assert second["clause"]["evidence"]["participating"]["quote"] == "does not participate"


def test_the_capped_side_of_a_participation_conflict_keeps_its_cap(capped_or_not):
    confirm(capped_or_not, "participating", False)

    result = confirm(capped_or_not, "participating", True)

    assert (result["status"], result["result"]["score"]) == ("ok", 35)
    assert result["clause"]["attributes"][CAP] == 3
    assert result["clause"]["user_confirmed"] == ["participating"]


def test_non_participation_can_be_chosen_when_only_the_cap_was_accepted(tmp_path):
    reply = CAPPED_REPLY | {"participating": quoted(True, "not in the section")}
    filing = filing_with(tmp_path, {"Section 4.1": reply}, CAPPED)

    assert confirm(filing, "participating", False)["clause"]["to_review"] == [CAP]
    assert confirm(filing, CAP, None)["status"] == "ok"


def test_participation_can_be_corrected_when_the_cap_is_in_doubt(tmp_path):
    text = "Section 4.1 Liquidation. Series A receives one times and no more."
    reply = {
        "series": "Series A",
        "multiple": quoted(1, "one times"),
        "participating": quoted(False, "and no more"),
        CAP: quoted(3, "not in the section"),
    }
    filing = filing_with(tmp_path, {"Section 4.1": reply}, text)

    assert confirm(filing, "participating", True)["clause"]["to_review"] == [CAP]
    assert confirm(filing, CAP, 3)["result"]["score"] == 35


def test_a_clause_that_lacks_a_required_value_can_be_completed(tmp_path):
    reply = {"series": "Series A", "multiple": quoted(1, "one times the original issue price")}
    filing = filing_with(tmp_path, {"Section 4.1": reply}, ONE)
    before = trace_bytes(filing)
    text = refusal(filing.deps, "confirm_value", **HANDLES, attribute="multiple", value=2)
    assert "multiple is not in doubt" in text
    assert trace_bytes(filing) == before

    ranked = confirm(filing, "seniority", "senior_to_common")
    assert (ranked["status"], ranked["result"]) == ("needs_review", None)
    assert ranked["clause"]["to_review"] == ["participating"]
    result = confirm(filing, "participating", False)

    assert (result["status"], result["result"]["score"]) == ("ok", 20)
    assert result["clause"]["user_supplied"] == ["participating", "seniority"]
    assert result["clause"]["evidence"]["multiple"]["quote"].startswith("one times")


def test_two_caps_and_non_participation_leave_every_side_open(tmp_path):
    half = CAPPED.replace("4.1", "4.3").replace("three times", "two times")
    cap = {CAP: quoted(2, "up to two times the original issue price")}
    replies = {
        "Section 4.1": CAPPED_REPLY | {"participating": None},
        "Section 4.2": NOT_CAPPED_REPLY,
        "Section 4.3": CAPPED_REPLY | {"participating": None} | cap,
    }
    filing = filing_with(tmp_path, replies, CAPPED, NOT_CAPPED, half)

    first = confirm(filing, CAP, 3)
    assert (first["status"], first["result"]) == ("needs_review", None)
    assert first["clause"]["to_review"] == ["participating"]
    capped = confirm(filing, "participating", True)
    assert (capped["status"], capped["result"]["score"]) == ("ok", 35)
    confirm(filing, CAP, None)
    uncapped = confirm(filing, "participating", False)
    assert (uncapped["status"], uncapped["result"]["score"]) == ("ok", 20)


BOARD_ID = "d/board_composition/1"
BOARD = (
    "Section 4.6 Election of Directors. Holders of Series A Preferred elect two directors. "
    "Holders of Common Stock elect two directors. The board has one independent director."
)
BOARD_REPLY = {
    "investor_seats": quoted(2, "Series A Preferred elect two directors"),
    "common_seats": quoted(2, "Common Stock elect two directors"),
    "independent_seats": quoted(1, "one independent director"),
}
SERIES_B_BOARD = "Section 4.7 Board of Directors. Holders of Series B Preferred elect one director."
SERIES_B_SEATS = {"investor_seats": quoted(1, "Series B Preferred elect one director")}


def record_clauses(filing, clauses, **source):
    text = filing.deps.store.get("d").text
    for clause in clauses:
        traces.append(
            TraceRecord(
                run_id="r1",
                document_id="d",
                clause_id=clause["clause_id"],
                step="extract",
                status=clause["status"],
                input={"clauses": len(clauses)} | source,
                output=clause,
                created_at=datetime.now(UTC),
                text_sha256=sha256_hex(text),
            ),
            filing.runs,
        )


def board_run(tmp_path, replies, *sections):
    filing = FilingWithFakeModel(tmp_path, replies, *sections)
    deps = filing.deps
    parsed = deps.store.get("d")
    found = extract_document(
        parsed.text,
        chunk(parsed, deps.variant, deps.count_tokens),
        document_id="d",
        client=filing.client,
        qdrant=deps.qdrant,
        embed=deps.embed,
        variant=deps.variant,
        clause_type=ClauseType.board_composition,
    )
    record_clauses(filing, [clause.model_dump(mode="json") for clause in found])
    return filing, found


def confirm_seats(filing, name, value):
    handles = HANDLES | {"clause_id": BOARD_ID}
    result = call(filing.deps, "confirm_value", **handles, attribute=name, value=value)
    return result.structured_content


def test_seats_of_two_series_that_may_add_up_are_settled_by_the_user(tmp_path):
    replies = {"Section 4.6": BOARD_REPLY, "Section 4.7": SERIES_B_SEATS}
    filing, (held,) = board_run(tmp_path, replies, BOARD, SERIES_B_BOARD)
    assert (held.status, held.to_review) == (Status.needs_review, ("investor_seats",))

    result = confirm_seats(filing, "investor_seats", 3)

    assert (result["status"], result["result"]["score"]) == ("ok", 20)
    assert result["clause"]["user_supplied"] == ["investor_seats"]


def test_a_seat_that_may_add_up_is_in_doubt_beside_another_doubt(tmp_path):
    replies = {
        "Section 4.6": BOARD_REPLY,
        "Section 4.7": SERIES_B_SEATS | {"common_seats": quoted(1, "not in the section")},
    }
    filing, (held,) = board_run(tmp_path, replies, BOARD, SERIES_B_BOARD)
    assert held.to_review == ("common_seats", "investor_seats")

    assert confirm_seats(filing, "investor_seats", 3)["clause"]["to_review"] == ["common_seats"]
    assert confirm_seats(filing, "common_seats", 2)["status"] == "ok"


def test_a_board_with_a_seat_that_no_count_covers_names_every_seat_to_check(tmp_path):
    board = f"{BOARD} The Chief Executive Officer shall also be a director."
    filing, (held,) = board_run(tmp_path, {"Section 4.6": BOARD_REPLY}, board)
    assert held.to_review == ("common_seats", "independent_seats", "investor_seats")
    assert held.evidence.keys() == set(held.to_review)

    confirm_seats(filing, "investor_seats", 2)
    confirm_seats(filing, "independent_seats", 1)
    result = confirm_seats(filing, "common_seats", 3)

    assert result["status"] == "ok"
    assert result["clause"]["user_confirmed"] == ["independent_seats", "investor_seats"]
    assert result["clause"]["user_supplied"] == ["common_seats"]


def test_a_conflict_recorded_without_its_doubts_puts_every_attribute_in_doubt(tmp_path):
    half = f"{HALF[:-1]} above three times the original issue price."
    cap = {CAP: quoted(4, "three times the original issue price")}
    replies = CONFLICT_REPLIES | {"Section 4.2": CONFLICT_REPLIES["Section 4.2"] | cap}
    filing = filing_with(tmp_path, replies, ONE, half)
    path = filing.runs / "r1" / "trace.jsonl"
    record = json.loads(path.read_text())
    assert record["output"].pop("to_review") == [CAP]
    path.write_text(json.dumps(record) + "\n")

    result = confirm(filing, "multiple", 1.5)

    assert (result["status"], result["result"]) == ("needs_review", None)
    assert result["clause"]["to_review"] == [
        "dividends_included",
        "original_issue_price",
        "participating",
        CAP,
        "seniority",
    ]


def test_a_conflict_without_other_doubts_records_that_there_are_none(conflict):
    (record,) = traces.read("r1", conflict.runs)
    assert record.output["to_review"] == []


def test_a_partly_filled_missing_clause_says_what_is_still_needed(tmp_path):
    filing = filing_with(tmp_path, {}, ONE)

    first = confirm(filing, "multiple", 2)

    assert first["status"] == "missing_evidence"
    assert first["clause"]["to_review"] == ["participating"]
    assert first["reason"] == "not settled yet: participating"
    scored = call(filing.deps, "score_clause", **HANDLES).structured_content
    assert (scored["status"], scored["reason"]) == ("missing_evidence", first["reason"])


def test_the_reason_leaves_out_what_the_user_has_settled(tmp_path):
    reply = CAPPED_REPLY | {
        "multiple": quoted(2, "one times the original issue price"),
        CAP: quoted(4, "up to three times the original issue price"),
    }
    filing = filing_with(tmp_path, {"Section 4.1": reply}, CAPPED)
    notes = [
        'Check by hand: multiple on page 1 was read as "1x" and as "7x"',
        f'Check by hand: {CAP} on page 2 was read as "a multiple of 3" and as "8"',
    ]
    path = filing.runs / "r1" / "trace.jsonl"
    record = json.loads(path.read_text())
    record["input"]["notes"] = notes
    path.write_text(json.dumps(record) + "\n")
    untouched = call(filing.deps, "score_clause", **HANDLES).structured_content
    assert untouched["reason"] == "; ".join(notes)

    result = confirm(filing, "multiple", 1)

    assert result["reason"] == f"not settled yet: {CAP}; {notes[1]}"
    assert confirm(filing, CAP, 3)["reason"] is None


def test_a_note_about_a_settled_and_an_open_value_is_left_out_of_the_reason(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {}, "Section 4.1 Liquidation. one x and")
    note = f"Check by hand: multiple, {CAP} read from a scanned page by one OCR reader only"
    stored = held(clause_id=LP1, to_review=["multiple", "participating", CAP])
    record_clauses(filing, [stored.model_dump(mode="json")], notes=[note])

    result = confirm(filing, "multiple", 2)

    assert result["reason"] == f"not settled yet: participating, {CAP}"


def two_caps(tmp_path):
    lower = CAPPED.replace("4.1", "4.2").replace("three times", "two times")
    cap = {CAP: quoted(2, "up to two times the original issue price")}
    replies = {"Section 4.1": CAPPED_REPLY, "Section 4.2": CAPPED_REPLY | cap}
    return filing_with(tmp_path, replies, CAPPED, lower)


def reading_of(filing, result):
    clause = ExtractedClause.model_validate_json(json.dumps(result["clause"]))
    sheet = build_fact_sheet(clause, score_clause(clause, rules_for(clause.clause_type)))
    paragraph = render_template(sheet)
    text = filing.deps.store.get("d").text
    report = verify_paragraph(paragraph, sheet, text, lambda _: None)
    assert report.passed, report.failures
    lines = _lines(ClauseReading(clause=clause, status=clause.status, sheet=sheet))
    return " ".join(claim.text for claim in paragraph.claims), lines, sheet, text


def test_a_cap_that_the_user_left_out_is_never_reported_as_not_found(tmp_path):
    filing = two_caps(tmp_path)

    result = confirm(filing, CAP, None)

    assert (result["status"], result["result"]["score"]) == ("ok", 40)
    assert result["clause"]["user_left_out"] == [CAP]
    words, lines, *_ = reading_of(filing, result)
    assert "is participating; you said the document states no cap." in words
    assert "was found" not in words
    assert f"{CAP}=not stated (left out by you)" in lines[1]
    chosen = confirm(filing, CAP, 3)
    assert "user_left_out" not in chosen["clause"]


@pytest.mark.parametrize("leave_out", [True, False])
def test_the_critic_checks_who_said_that_there_is_no_cap(tmp_path, leave_out):
    if leave_out:
        filing = two_caps(tmp_path)
        result = confirm(filing, CAP, None)
    else:
        reply = CAPPED_REPLY | {CAP: None, "multiple": quoted(1, "not in the section")}
        filing = filing_with(tmp_path, {"Section 4.1": reply}, CAPPED)
        result = confirm(filing, "multiple", 1)
    _, _, sheet, text = reading_of(filing, result)
    found = "The preferred stock is participating; no cap on participation was found."
    said = "The preferred stock is participating; you said the document states no cap."
    denied = "The preferred stock is participating; it is false that you said the document "
    denied += "states no cap."
    source = AttributeSource(name="participating")

    def passes(wording):
        paragraph = Paragraph(claims=(Claim(text=wording, source=source),), is_fallback=False)
        return verify_paragraph(paragraph, sheet, text, lambda _: None).passed

    assert (passes(found), passes(said)) == (not leave_out, leave_out)
    assert not passes(denied)
    assert passes("The preferred stock is participating.")


ABOUT_MULTIPLE = AttributeSource(name="multiple")
MULT, PART, CAP_RULE, BASE = (
    RuleSource(rule_id=f"LP-{n}") for n in ("MULT", "PART", "CAP", "BASE")
)


@pytest.fixture(scope="module")
def typed_and_quoted(tmp_path_factory):
    typed = filing_with(tmp_path_factory.mktemp("typed"), {}, CAPPED)
    confirm(typed, "multiple", 2)
    confirm(typed, CAP, 3)
    typed_result = confirm(typed, "participating", True)
    reply = CAPPED_REPLY | {"multiple": quoted(2, "2x the original issue price")}
    text = CAPPED.replace("one times", "2x")
    quoted_filing = filing_with(tmp_path_factory.mktemp("quoted"), {"Section 4.1": reply}, text)
    clause = traces.read("r1", quoted_filing.runs)[0].output
    return reading_of(typed, typed_result)[2:], reading_of(quoted_filing, {"clause": clause})[2:]


def failures_of(sheet_and_text, wording, source):
    paragraph = Paragraph(claims=(Claim(text=wording, source=source),), is_fallback=False)
    report = verify_paragraph(paragraph, *sheet_and_text, lambda _: None)
    return [failure.message for failure in report.failures]


@pytest.mark.parametrize(
    ("wording", "source"),
    [
        ("The document states a 2x liquidation preference, which adds 30 points.", MULT),
        ("The term sheet says the preferred stock is participating, which adds 20 points.", PART),
        ("The preferred stock is participating, so the risk score is 65.", BASE),
        ("The 3x cap lowers the score by 5 points.", CAP_RULE),
    ],
)
def test_a_rule_claim_must_say_that_a_value_was_typed(typed_and_quoted, wording, source):
    typed, quoted_in_the_document = typed_and_quoted
    assert "does not say 'supplied by you'" in failures_of(typed, wording, source)[0]
    assert failures_of(quoted_in_the_document, wording, source) == []


@pytest.mark.parametrize(
    ("wording", "source"),
    [
        ("The liquidation preference is 2x, supplied by you, which adds 30 points.", MULT),
        ("The participating preferred stock adds 20 points, supplied by you.", PART),
        ("The preference, supplied by you, is 2x.", ABOUT_MULTIPLE),
        ("This rule adds 30 points.", MULT),
        ("The risk score is 65.", BASE),
    ],
)
def test_a_claim_with_the_exact_suffix_or_without_a_typed_value_passes(
    typed_and_quoted, wording, source
):
    assert failures_of(typed_and_quoted[0], wording, source) == []


@pytest.mark.parametrize(
    ("wording", "source"),
    [
        ("The term sheet states a 2x liquidation preference, not supplied by you.", ABOUT_MULTIPLE),
        ("The preference is 2x, supplied by you, but never supplied by you.", ABOUT_MULTIPLE),
        ("The preference is 2x, and not, supplied by you.", ABOUT_MULTIPLE),
        ("The preference is 2x, supplied by your lawyer.", ABOUT_MULTIPLE),
        ("A 2x preference, which was not supplied by you, adds 30 points.", MULT),
        ("This rule adds 30 points, supplied by you.", MULT),
    ],
)
def test_the_origin_must_be_the_exact_suffix(typed_and_quoted, wording, source):
    assert "supplied by you" in failures_of(typed_and_quoted[0], wording, source)[0]


def test_a_rule_claim_may_not_mix_a_typed_value_with_a_quoted_one(tmp_path):
    reply = CAPPED_REPLY | {CAP: quoted(9, "up to three times the original issue price")}
    filing = filing_with(tmp_path, {"Section 4.1": reply}, CAPPED)
    read = reading_of(filing, confirm(filing, CAP, 2.5))[2:]

    mixed = "The preferred stock is participating with a 2.5x cap, supplied by you, for -5 points."
    assert "values from different origins" in failures_of(read, mixed, CAP_RULE)[0]
    alone = "The 2.5x cap, supplied by you, lowers the score by 5 points."
    assert failures_of(read, alone, CAP_RULE) == []


@pytest.mark.parametrize(
    ("name", "claim"),
    [
        ("Series B", "The series name is Series B, supplied by you."),
        ("Gold Round 7", "The preferred stock has a series name, supplied by you."),
        ("Series\u00a0B", "The preferred stock has a series name, supplied by you."),
    ],
)
def test_a_typed_series_name_is_marked_in_the_reading_and_the_table(tmp_path, name, claim):
    reply = CONFLICT_REPLIES["Section 4.1"] | {"series": "Series Z"}
    filing = filing_with(tmp_path, {"Section 4.1": reply}, ONE)

    result = confirm(filing, "series", name)

    assert result["status"] == "ok"
    words, lines, sheet, text = reading_of(filing, result)
    assert claim in words
    assert f"Series: {' '.join(name.split())} (supplied by you)" in lines[0]
    source = AttributeSource(name="series")
    assert failures_of((sheet, text), claim, source) == []
    unmarked = claim.replace(", supplied by you", "")
    assert "does not say 'supplied by you'" in failures_of((sheet, text), unmarked, source)[0]
    assert failures_of((sheet, text), "The series name is Series C, supplied by you.", source)
    assert failures_of((sheet, text), "The stock is preferred, supplied by you.", source)


def test_a_series_name_from_the_document_is_not_marked(tmp_path):
    filing = filing_with(tmp_path, CONFLICT_REPLIES, ONE, HALF)
    words, lines, sheet, text = reading_of(filing, confirm(filing, "multiple", 1))
    assert "series name" not in words
    assert "Series: Series A |" in lines[0]
    source = AttributeSource(name="series")
    assert failures_of((sheet, text), "The series name is Series A, supplied by you.", source)


def test_a_series_name_that_the_user_left_out_is_marked_in_the_table(tmp_path):
    reply = CONFLICT_REPLIES["Section 4.1"] | {"series": "Series Z"}
    filing = filing_with(tmp_path, {"Section 4.1": reply}, ONE)
    _, lines, *_ = reading_of(filing, confirm(filing, "series", None))
    assert "Series: not stated (left out by you)" in lines[0]


@pytest.mark.parametrize("name", ["common", " Common ", "Common Stock"])
def test_the_common_stock_is_not_a_series_name(tmp_path, name):
    reply = CONFLICT_REPLIES["Section 4.1"] | {"series": "Series Z"}
    filing = filing_with(tmp_path, {"Section 4.1": reply}, ONE)
    before = trace_bytes(filing)
    text = refusal(filing.deps, "confirm_value", **HANDLES, attribute="series", value=name)
    assert "series must name preferred stock, not the common" in text
    assert trace_bytes(filing) == before


UNNAMED = (
    "Section 4.2 Liquidation Preference. The holders receive 1.5 times the original issue price "
    "and do not participate."
)
UNNAMED_REPLY = {
    "multiple": quoted(1.5, "1.5 times the original issue price"),
    "participating": quoted(False, "do not participate"),
}
LP2 = "d/liquidation_preference/2"


def test_a_value_that_the_contradicting_clause_states_keeps_its_quote(tmp_path):
    replies = {"Section 4.1": CONFLICT_REPLIES["Section 4.1"], "Section 4.2": UNNAMED_REPLY}
    filing = filing_with(tmp_path, replies, ONE, UNNAMED)

    result = confirm(filing, "multiple", 1.5)

    assert (result["status"], result["result"]["score"]) == ("ok", 35)
    clause = result["clause"]
    assert clause["evidence"]["multiple"]["quote"] == "1.5 times the original issue price"
    assert (clause["user_confirmed"], "user_supplied" in clause) == (["multiple"], False)
    scored = call(filing.deps, "score_clause", **HANDLES).structured_content
    assert scored["result"]["score"] == 35


def test_a_value_of_a_clause_that_did_not_cause_the_doubt_gives_no_quote(tmp_path):
    series_b = HALF.replace("Series A", "Series B").replace("4.2", "4.3")
    doubtful = CONFLICT_REPLIES["Section 4.1"] | {"multiple": quoted(1, "not in the section")}
    replies = {
        "Section 4.1": doubtful,
        "Section 4.3": CONFLICT_REPLIES["Section 4.2"] | {"series": "Series B"},
    }
    filing = filing_with(tmp_path, replies, ONE, series_b)

    result = confirm(filing, "multiple", 1.5)

    assert result["clause"]["user_supplied"] == ["multiple"]
    assert "multiple" not in result["clause"]["evidence"]


def test_a_choice_that_contradicts_another_clause_wins_with_a_warning(tmp_path):
    rejected = UNNAMED_REPLY | {"multiple": quoted(1.5, "not in the section")}
    replies = {"Section 4.1": CONFLICT_REPLIES["Section 4.1"], "Section 4.2": rejected}
    filing = filing_with(tmp_path, replies, ONE, UNNAMED)
    unnamed = HANDLES | {"clause_id": LP2, "attribute": "multiple"}

    def choose(value):
        return call(filing.deps, "confirm_value", **unnamed, value=value).structured_content

    result = choose(1.5)

    assert (result["status"], result["result"]["score"]) == ("ok", 35)
    assert result["warnings"] == [f"multiple contradicts clause {LP1!r}"]
    assert traces.read("r1", filing.runs)[-1].output["warnings"] == result["warnings"]
    named = call(filing.deps, "score_clause", **HANDLES).structured_content
    assert (named["status"], named["result"]["score"]) == ("ok", 20)
    assert choose(1)["warnings"] == []


def test_the_warning_uses_what_the_user_chose_for_the_other_clause(tmp_path):
    replies = {"Section 4.1": CONFLICT_REPLIES["Section 4.1"], "Section 4.2": UNNAMED_REPLY}
    filing = filing_with(tmp_path, replies, ONE, UNNAMED)

    assert confirm(filing, "multiple", 1)["warnings"] == [f"multiple contradicts clause {LP2!r}"]
    assert confirm(filing, "multiple", 1.5)["warnings"] == []
    unnamed = HANDLES | {"clause_id": LP2, "attribute": "multiple"}
    second = call(filing.deps, "confirm_value", **unnamed, value=1.5).structured_content
    assert (second["status"], second["warnings"]) == ("ok", [])


@pytest.mark.parametrize(
    ("series", "warnings"),
    [("Series B Preferred Stock", [f"multiple contradicts clause {LP1!r}"]), ("Series C", [])],
)
def test_a_typed_series_name_is_compared_with_that_series_only(tmp_path, series, warnings):
    series_b = CONFLICT_REPLIES["Section 4.1"] | {"series": "Series B"}
    replies = {
        "Section 4.1": series_b,
        "Section 4.2": CONFLICT_REPLIES["Section 4.2"] | {"series": "Series Z"},
    }
    filing = filing_with(tmp_path, replies, ONE.replace("Series A", "Series B"), HALF)
    unnamed = HANDLES | {"clause_id": LP2}
    call(filing.deps, "confirm_value", **unnamed, attribute="multiple", value=1.5)

    named = call(filing.deps, "confirm_value", **unnamed, attribute="series", value=series)

    assert named.structured_content["status"] == "ok"
    assert named.structured_content["warnings"] == warnings


def test_two_named_series_with_different_terms_give_no_warning(tmp_path):
    series_b = HALF.replace("Series A", "Series B")
    replies = {
        "Section 4.1": CONFLICT_REPLIES["Section 4.1"] | {"multiple": quoted(1, "not there")},
        "Section 4.2": CONFLICT_REPLIES["Section 4.2"] | {"series": "Series B"},
    }
    filing = filing_with(tmp_path, replies, ONE, series_b)
    assert confirm(filing, "multiple", 1)["warnings"] == []


def test_query_graph_uses_the_settled_clause_of_every_type(tmp_path):
    filing, _ = board_run(tmp_path, {"Section 4.6": BOARD_REPLY | {"common_seats": None}}, BOARD)
    run = {"document_id": "d", "run_id": "r1"}
    before = call(filing.deps, "query_graph", **run).structured_content
    assert before["not_checked"] == [BOARD_ID]

    for name, seats in (("common_seats", 2), ("investor_seats", 2), ("independent_seats", 1)):
        settled = confirm_seats(filing, name, seats)
    assert settled["status"] == "ok"

    after = call(filing.deps, "query_graph", **run).structured_content
    assert after["not_checked"] == []
    assert list(after["expansions"]) == ["board_composition"]


def test_a_stored_choice_that_is_no_longer_valid_is_refused_with_its_reason(conflict):
    confirm(conflict, "multiple", 1.5)
    path = conflict.runs / "r1" / "trace.jsonl"
    *lines, last = path.read_text().splitlines()
    record = json.loads(last)
    record["input"]["value"] = -1
    path.write_text("\n".join([*lines, json.dumps(record)]) + "\n")
    before = trace_bytes(conflict)
    deal = {"exit_value": "10", "invested": "1", "ownership": "0.1"}
    graph = {"document_id": "d", "run_id": "r1"}

    for tool, arguments in (
        ("score_clause", HANDLES),
        ("simulate_payout", HANDLES | deal),
        ("query_graph", graph),
        ("confirm_value", HANDLES | {"attribute": "multiple", "value": 1.5}),
    ):
        text = refusal(conflict.deps, tool, **arguments)
        assert f"a stored choice for clause {LP1!r} in run 'r1' is no longer valid" in text
        assert "multiple: Input should be greater than 0" in text
        assert "extract the clauses again" in text
    assert trace_bytes(conflict) == before


def test_confirm_value_says_that_it_changes_state(tmp_path):
    async def body(client):
        (tool,) = [t for t in (await client.list_tools()).tools if t.name == "confirm_value"]
        assert tool.annotations.read_only_hint is False
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is False

    session(tmp_path, body)


SCAN = "Section 4.1 Liquidation. Series A gets 2x its price and is participating, capped at 3x."
VOTE = "The holders of 70% of the Preferred Stock approve any sale."
SCANNED_TERMS = {
    "multiple": (2.0, "2x"),
    "participating": (True, "is participating"),
    CAP: (3.0, "capped at 3x"),
}


def scanned_clause(text, clause_type, terms):
    evidence = {
        name: {
            "quote": quote,
            "span": {"start": text.index(quote), "end": text.index(quote) + len(quote)},
        }
        for name, (_, quote) in terms.items()
    }
    return ExtractedClause.model_validate(
        {
            "document_id": "d",
            "clause_id": LP1,
            "clause_type": clause_type,
            "status": "ok",
            "spans": [{"start": 0, "end": len(text), "chunk_id": "c"}],
            "attributes": {name: value for name, (value, _) in terms.items()},
            "evidence": evidence,
        }
    )


@pytest.mark.parametrize(
    ("text", "misread", "clause_type", "terms", "one_reader", "two_readers"),
    [
        (
            SCAN,
            SCAN.replace("3x", "8x"),
            ClauseType.liquidation_preference,
            SCANNED_TERMS,
            ("multiple", CAP),
            (CAP,),
        ),
        (
            SCAN,
            SCAN.replace("2x", "7x"),
            ClauseType.liquidation_preference,
            SCANNED_TERMS,
            ("multiple", CAP),
            ("multiple",),
        ),
        (
            VOTE,
            VOTE.replace("70%", "10%"),
            ClauseType.protective_provisions,
            {
                "voting_threshold": ("supermajority", "70% of the Preferred Stock"),
                "veto_matters": (["liquidation_or_sale"], "approve any sale"),
            },
            ("voting_threshold",),
            ("voting_threshold",),
        ),
        (
            VOTE,
            VOTE.replace("70%", "10%"),
            ClauseType.drag_along,
            {"trigger_holders": (["preferred_majority"], "70% of the Preferred Stock")},
            ("trigger_holders",),
            ("trigger_holders",),
        ),
    ],
)
def test_the_ocr_checks_put_exactly_the_doubtful_values_in_doubt(
    text, misread, clause_type, terms, one_reader, two_readers
):
    clause = scanned_clause(text, clause_type, terms)
    pages = (scanned(1, 0, len(text)),)

    once, _ = review_ocr_numbers(clause, pages)
    twice, _, _ = compare_ocr_numbers(clause, text, pages, lambda image: PageReading(text=misread))

    assert (once.status, once.to_review) == (Status.needs_review, one_reader)
    assert (twice.status, twice.to_review) == (Status.needs_review, two_readers)


def test_a_misread_number_is_not_scored_before_the_user_confirms_it(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {}, SCAN)
    text = filing.deps.store.get("d").text
    clause = scanned_clause(text, ClauseType.liquidation_preference, SCANNED_TERMS)
    pages = (scanned(1, 0, len(text)),)
    misread = PageReading(text=text.replace("2x", "7x"))
    held_clause, notes, _ = compare_ocr_numbers(clause, text, pages, lambda image: misread)
    record_clauses(filing, [held_clause.model_dump(mode="json")], notes=list(notes))

    ranked = confirm(filing, "seniority", "senior_to_common")
    assert (ranked["status"], ranked["result"]) == ("needs_review", None)
    assert "not settled yet: multiple" in ranked["reason"]
    assert confirm(filing, "multiple", 2)["status"] == "ok"
