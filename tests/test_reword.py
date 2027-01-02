import json
from types import SimpleNamespace

import pytest
from anthropic.types.messages import MessageBatchIndividualResponse

from tarot.ontology.clauses import ClauseType
from tarot.synthetic import reword as r
from tarot.synthetic.__main__ import main
from tarot.synthetic.sft import export_sft

LIQUIDATION = ClauseType.liquidation_preference
TEXT = "On a liquidation, holders first receive 1.5x the original purchase price."
NEW_TEXT = (
    "If the company is wound up, holders are first paid 1.5 times the original purchase price."
)
NEW_QUOTE = "1.5 times the original purchase price"
TARGET = {"multiple": {"value": 1.5, "quote": "1.5x the original purchase price"}}
SOURCE = r.Source(LIQUIDATION, TEXT, TARGET, 7, "syn-7-00000")
README = (
    "# Data\n\nTraining permission: not confirmed\n\n"
    "<!-- counts:start -->\nNot built yet.\n<!-- counts:end -->\n\nEnd.\n"
)
G1_TEXT = "The G1 filing.\n\nIts  clause is long."
G3_TEXT = "The G3 filing text."


def _result(custom_id, text, stop="end_turn"):
    message = {
        "id": "msg",
        "type": "message",
        "role": "assistant",
        "model": "fake",
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }
    result = {"type": "succeeded", "message": message}
    return MessageBatchIndividualResponse.model_validate({"custom_id": custom_id, "result": result})


def _failed(custom_id, kind):
    return MessageBatchIndividualResponse.model_validate(
        {"custom_id": custom_id, "result": {"type": kind}}
    )


class FakeClaude:
    """Answers a batch with `answer(params)`, and returns the results in reverse order."""

    def __init__(self, answer):
        self.answer = answer
        self.created = []
        self.polls = 0
        self.messages = SimpleNamespace(batches=self)

    def create(self, requests):
        self.created.append(requests)
        return SimpleNamespace(id=f"batch-{len(self.created)}")

    def retrieve(self, batch_id):
        self.polls += 1
        status = "in_progress" if self.polls == 1 else "ended"
        return SimpleNamespace(processing_status=status)

    def results(self, batch_id):
        requests = self.created[int(batch_id.removeprefix("batch-")) - 1]
        for request in reversed(requests):
            reply = self.answer(request["params"])
            if isinstance(reply, str):
                yield _result(request["custom_id"], reply)
            else:
                yield reply(request["custom_id"])


def _ask(user):
    return r.Ask("fake", "low", "system", user, {"type": "object", "properties": {}})


def _reply(text=NEW_TEXT, **quotes):
    return json.dumps({"text": text, "quotes": quotes or {"multiple": NEW_QUOTE}})


def _is_rewording(params):
    return "text" in params["output_config"]["format"]["schema"]["properties"]


def _reword_everything(params):
    """Keeps the clause and its quotes, and adds a harmless sentence in front."""
    if not _is_rewording(params):
        return "{}"
    request = json.loads(params["messages"][0]["content"])
    quotes = {name: fact["quote"] for name, fact in request["facts"].items()}
    return _reply(f"The parties agree as follows. {request['clause']}", **quotes)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(r, "POLL_SECONDS", 0)


@pytest.fixture
def golden(tmp_path):
    folder = tmp_path / "golden"
    (folder / "g1_extraction").mkdir(parents=True)
    (folder / "g3_readings").mkdir()
    (folder / "g1_extraction" / "pilot.txt").write_text("edgar-g1\n")
    (folder / "g1_extraction" / "main.txt").write_text("")
    (folder / "g1_extraction" / "g1.json").write_text(
        json.dumps([{"data": {"document_id": "edgar-g1", "text": G1_TEXT}}])
    )
    g3 = {"document_id": "edgar-g3", "text_sha256": r.text_hash(G3_TEXT)}
    (folder / r.G3_DOCUMENTS).write_text(json.dumps(g3) + "\n")
    return folder


# Rewording


def test_good_rewording_keeps_our_values_and_takes_the_new_quotes():
    row = r.reworded_row(SOURCE, _reply())
    assert row["target"] == {"multiple": {"value": 1.5, "quote": NEW_QUOTE}}
    assert NEW_TEXT in row["prompt"][1]["content"]
    assert (row["seed"], row["document_id"], row["source"]) == (7, "syn-7-00000", "reworded")


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (
            _reply(
                NEW_TEXT.replace("1.5 times", "1x"),
                multiple=NEW_QUOTE.replace("1.5 times", "1x"),
            ),
            "failed_checks",
        ),
        (_reply(multiple="one and a half times the original purchase price"), "failed_checks"),
        (_reply(multiple=""), "failed_checks"),
        (_reply(multiple=NEW_QUOTE, participating="holders are first paid"), "other_attributes"),
        (json.dumps({"text": NEW_TEXT, "quotes": {}}), "other_attributes"),
        (_reply(f" {TEXT}\n", multiple=TARGET["multiple"]["quote"]), "unchanged"),
        (_reply("  "), "invalid_reply"),
        ("not json", "invalid_reply"),
        ("[]", "invalid_reply"),
    ],
    ids=[
        "1.5x-became-1x",
        "lost-quote",
        "empty-quote",
        "extra-attribute",
        "missing-attribute",
        "unchanged",
        "blank",
        "not-json",
        "not-an-object",
    ],
)
def test_bad_rewording_is_dropped_with_its_reason(reply, reason):
    assert r.reworded_row(SOURCE, reply) == reason


def test_rewording_that_loses_the_series_name_is_dropped():
    text = f"{TEXT} The Series A Preferred Stock ranks senior to the Common Stock."
    target = TARGET | {
        "series": "Series A",
        "seniority": {
            "value": "senior_to_common",
            "quote": "The Series A Preferred Stock ranks senior to the Common Stock.",
        },
    }
    source = r.Source(LIQUIDATION, text, target, 7, "syn-7-00000")
    quote = "The {} Preferred Stock ranks senior to the Common Stock."
    kept, lost = (
        r.reworded_row(
            source,
            _reply(f"{NEW_TEXT} {quote.format(s)}", multiple=NEW_QUOTE, seniority=quote.format(s)),
        )
        for s in ("Series A", "Series B")
    )
    assert kept["target"]["series"] == "Series A"
    assert lost == "failed_checks"


@pytest.mark.parametrize(
    ("reading", "added"),
    [
        ({}, False),
        ({"multiple": {"value": 1.5, "quote": NEW_QUOTE}, "participating": None}, False),
        ({"participating": {"value": True, "quote": "anything"}}, True),
        ({"series": "Series A"}, True),
    ],
)
def test_reading_that_claims_a_null_attribute_counts_as_an_added_fact(reading, added):
    assert r.adds_a_fact(LIQUIDATION, NEW_TEXT, TARGET, json.dumps(reading)) is added


def test_unreadable_reading_does_not_clear_a_row():
    assert r.adds_a_fact(LIQUIDATION, NEW_TEXT, TARGET, "not json")


def test_prompt_names_what_is_not_stated_and_asks_for_no_value():
    ask = r.reword_ask(SOURCE, r.STYLES[0])
    request = json.loads(ask.user)
    assert request["not_stated"] == [
        "dividends_included",
        "original_issue_price",
        "participating",
        "participation_cap_multiple",
        "seniority",
        "series",
    ]
    assert ask.schema["properties"]["quotes"]["properties"] == {"multiple": {"type": "string"}}


def test_picks_never_repeat_a_clause_in_the_same_style():
    sources = {LIQUIDATION: [SOURCE, r.Source(LIQUIDATION, NEW_TEXT, TARGET, 7, "syn-7-00001")]}
    picked = r.pick_rewordings(sources, 100, 0)
    assert len(picked) == 2 * len(r.STYLES)
    assert len({(source.text, style) for source, style in picked}) == len(picked)
    assert len(r.pick_rewordings(sources, 3, 0)) == 3


def test_reword_writes_checked_rows_and_keeps_null_targets_null(tmp_path):
    out = tmp_path / "reworded.jsonl"
    dropped = r.reword(FakeClaude(_reword_everything), 12, 99999, 4, out)
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    report = json.loads((tmp_path / "reworded.report.json").read_text())
    assert rows
    assert len(rows) + sum(dropped.values()) == report["asked"] == 4 * len(ClauseType)
    assert report["rejected"] == dict(dropped)
    targets = {
        (s.document_id, t.value): s.target
        for t, unique in r.reword_sources(12, 99999).items()
        for s in unique
    }
    for row in rows:
        original = targets[row["document_id"], row["clause_type"]]
        assert row["seed"] == 99999
        assert row["target"].keys() == original.keys()
        for name in original.keys() - {"series"}:
            assert row["target"][name]["value"] == original[name]["value"]


def test_reword_drops_and_counts_a_row_when_the_reading_finds_more(tmp_path):
    def answer(params):
        if _is_rewording(params):
            return _reword_everything(params)
        return json.dumps({"invented": {"value": True, "quote": "x"}})

    out = tmp_path / "reworded.jsonl"
    dropped = r.reword(FakeClaude(answer), 6, 0, 2, out)
    assert dropped["added_fact"] > 0
    assert out.read_text() == ""


def test_reword_drops_a_row_when_its_reading_is_refused(tmp_path):
    def answer(params):
        if _is_rewording(params):
            return _reword_everything(params)
        return lambda custom_id: _result(custom_id, "", "refusal")

    out = tmp_path / "reworded.jsonl"
    assert r.reword(FakeClaude(answer), 6, 0, 2, out)["reading_refusal"] > 0
    assert out.read_text() == ""


@pytest.mark.parametrize("seed", [-1, 100000])
def test_reword_refuses_an_evaluation_seed_before_calling_claude(tmp_path, seed):
    claude = FakeClaude(_reword_everything)
    with pytest.raises(ValueError, match="training seed must be in"):
        r.reword(claude, 1, seed, 1, tmp_path / "new" / "out.jsonl")
    assert not claude.created
    assert not (tmp_path / "new").exists()


# Batches


def test_results_in_another_order_match_their_asks(tmp_path):
    claude = FakeClaude(lambda params: f"answer to {params['messages'][0]['content']}")
    replies = r.run_batch(claude, [_ask("a"), _ask("b"), _ask("c")], tmp_path / "s.json")
    assert [reply.text for reply in replies] == ["answer to a", "answer to b", "answer to c"]


@pytest.mark.parametrize("stop", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_reply_that_did_not_finish_is_a_problem_and_its_text_is_unused(tmp_path, stop):
    claude = FakeClaude(lambda params: lambda i: _result(i, '{"text": "half', stop))
    [reply] = r.run_batch(claude, [_ask("a")], tmp_path / "s.json")
    assert (reply.text, reply.problem, reply.output_tokens) == (None, stop, 5)


def test_errored_request_is_a_problem():
    error = {"type": "error", "error": {"type": "api_error", "message": "x"}}
    response = MessageBatchIndividualResponse.model_validate(
        {"custom_id": "row-0", "result": {"type": "errored", "error": error}}
    )
    assert r._reply(response) == r.Reply(None, "errored")


@pytest.mark.parametrize("kind", ["expired", "canceled"])
def test_request_without_a_message_is_a_problem(tmp_path, kind):
    claude = FakeClaude(lambda params: lambda i: _failed(i, kind))
    [reply] = r.run_batch(claude, [_ask("a")], tmp_path / "s.json")
    assert (reply.text, reply.problem) == (None, kind)


def test_missing_result_is_a_problem(tmp_path):
    claude = FakeClaude(lambda params: lambda i: _result("row-99", "other"))
    [reply] = r.run_batch(claude, [_ask("a")], tmp_path / "s.json")
    assert (reply.text, reply.problem) == (None, "no_result")


def test_second_run_reuses_the_batch_that_was_paid_for(tmp_path):
    claude = FakeClaude(lambda params: "yes")
    first = r.run_batch(claude, [_ask("a")], tmp_path / "s.json")
    assert r.run_batch(claude, [_ask("a")], tmp_path / "s.json") == first
    assert len(claude.created) == 1
    with pytest.raises(ValueError, match="other requests"):
        r.run_batch(claude, [_ask("b")], tmp_path / "s.json")
    assert len(claude.created) == 1


# Permission


@pytest.mark.parametrize("command", [["reword"], ["label-real", "filings", "--g3-dir", "g3"]])
def test_commands_do_not_call_claude_without_recorded_permission(tmp_path, monkeypatch, command):
    (tmp_path / "data" / "training").mkdir(parents=True)
    (tmp_path / r.README).write_text(README)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("tarot.synthetic.__main__.Anthropic", lambda: pytest.fail("called Claude"))
    with pytest.raises(ValueError, match="does not record"):
        main(command)


def test_recorded_permission_is_accepted(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text(README.replace("not confirmed", "confirmed by A. Person, 2027-01-09"))
    r.require_permission(readme)


# Reserved filings


def test_reserved_filings_are_refused_by_id_and_by_text(golden):
    reserved = r.load_reserved(golden)
    for document_id in ("edgar-g1", "edgar-g3"):
        with pytest.raises(ValueError, match="is a G1 or G3 filing"):
            reserved.refuse(document_id, r.text_hash("other text"))
    for text in (" The G1 filing. Its clause\nis long. ", G3_TEXT):
        with pytest.raises(ValueError, match="same text as a G1 or G3 filing"):
            reserved.refuse("edgar-copy", r.text_hash(text))
    reserved.refuse("edgar-new", r.text_hash("other text"))


def test_missing_or_empty_g3_list_stops(golden):
    (golden / r.G3_DOCUMENTS).write_text("")
    with pytest.raises(ValueError, match="is empty"):
        r.load_reserved(golden)
    (golden / r.G3_DOCUMENTS).unlink()
    with pytest.raises(ValueError, match="is missing"):
        r.load_reserved(golden)


def test_g1_list_and_texts_must_name_the_same_filings(golden):
    (golden / "g1_extraction" / "main.txt").write_text("edgar-other\n")
    with pytest.raises(ValueError, match="do not name the same filings"):
        r.load_reserved(golden)


# Real clauses

CHARTER = (
    "ARTICLE IV\n\n1. Dividends. Nothing here.\n\n"
    "2. Liquidation Preference. {clause}\n\n3. Notices. By post.\n"
)


@pytest.fixture
def filings(tmp_path):
    folder = tmp_path / "filings"
    folder.mkdir()
    (folder / "edgar-new.txt").write_text(CHARTER.format(clause=TEXT))
    return folder


def _real(filings, golden, flagged=lambda text: False):
    return r.real_clauses(
        filings, r.load_reserved(golden), lambda s: len(s.split()), flagged, 40, 0
    )


def test_real_clauses_come_from_matching_headings(filings, golden):
    clauses, dropped = _real(filings, golden)
    assert [(c.clause_type, c.document_id) for c in clauses] == [(LIQUIDATION, "edgar-new")]
    assert TEXT in clauses[0].text
    assert "Notices" not in clauses[0].text
    assert not dropped


@pytest.mark.parametrize("name", ["edgar-g1", "edgar-g3"])
def test_reserved_filing_in_the_folder_stops_before_claude(filings, golden, tmp_path, name):
    (filings / f"{name}.txt").write_text("Any text.")
    claude = FakeClaude(lambda params: "{}")
    out = tmp_path / "out" / "real.jsonl"
    with pytest.raises(ValueError, match="is a G1 or G3 filing"):
        r.label_real(claude, filings, r.load_reserved(golden), len, lambda text: False, 40, 0, out)
    assert not claude.created
    assert not out.parent.exists()


def test_copy_of_a_reserved_filing_under_another_id_stops(filings, golden):
    (filings / "edgar-copy.txt").write_text(G3_TEXT)
    with pytest.raises(ValueError, match="edgar-copy has the same text"):
        _real(filings, golden)


def test_clause_that_is_also_in_g1_is_dropped_and_counted(filings, golden):
    [clause], _ = _real(filings, golden)
    data = {"document_id": "edgar-g1", "text": f"Start. {clause.text}\nEnd."}
    (golden / "g1_extraction" / "g1.json").write_text(json.dumps([{"data": data}]))
    clauses, dropped = _real(filings, golden)
    assert clauses == []
    assert dropped == {"text_in_reserved_filing": 1}


LONG_CLAUSE = (
    "On a liquidation the holders of preferred stock first receive one times the original "
    "purchase price and then share what is left with the holders of common stock on an "
    "as-converted basis until every holder has been paid in full under this certificate."
)


def _reserve_g3(golden, tmp_path, text):
    folder = tmp_path / "g3"
    folder.mkdir()
    (folder / "edgar-g3.txt").write_text(text)
    parsed = r._filings(folder)["edgar-g3"].text
    row = {"document_id": "edgar-g3", "text_sha256": r.text_hash(parsed)}
    (golden / r.G3_DOCUMENTS).write_text(json.dumps(row) + "\n")
    return folder


def _from(filings, reserved):
    return r.real_clauses(filings, reserved, lambda s: len(s.split()), lambda text: False, 40, 0)


def test_amended_copy_of_a_g3_filing_is_left_out_and_counted(filings, golden, tmp_path):
    original = CHARTER.format(clause=LONG_CLAUSE)
    folder = _reserve_g3(golden, tmp_path, original)
    (filings / "edgar-new.txt").write_text(original.replace("2. Liq", "5. Liq") + "\nAmended.\n")
    clauses, dropped = _from(filings, r.load_reserved(golden, folder))
    assert clauses == []
    assert dropped == {"amended_reserved_filing": 1}


def test_renumbered_g3_clause_in_another_filing_is_dropped(filings, golden, tmp_path):
    folder = _reserve_g3(golden, tmp_path, CHARTER.format(clause=LONG_CLAUSE))
    other = " ".join(f"word{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(200))
    (filings / "edgar-new.txt").write_text(
        f"1. Purpose. {other}.\n\n7. Liquidation Preference. {LONG_CLAUSE}\n"
    )
    clauses, dropped = _from(filings, r.load_reserved(golden, folder))
    assert clauses == []
    assert dropped == {"text_in_reserved_filing": 1}


def test_shared_text_limit_is_exactly_70_percent():
    shingles = frozenset(map(str, range(10)))
    for shared, same in ((7, True), (6, False)):
        text = frozenset(map(str, range(shared)))
        assert r.Reserved(frozenset(), frozenset(), (text,)).shares_text(shingles) is same


def test_clause_too_short_to_compare_is_dropped(filings, golden):
    (filings / "edgar-new.txt").write_text(CHARTER.format(clause="Reserved."))
    clauses, dropped = _real(filings, golden)
    assert clauses == []
    assert dropped == {"too_short": 1}


def test_g3_folder_must_hold_the_reserved_texts(golden, tmp_path):
    folder = _reserve_g3(golden, tmp_path, G3_TEXT)
    (folder / "edgar-g3.txt").write_text("Another version.")
    with pytest.raises(ValueError, match="does not hold the reserved text of edgar-g3"):
        r.load_reserved(golden, folder)
    (folder / "edgar-g3.txt").unlink()
    with pytest.raises(ValueError, match="does not hold the reserved text of edgar-g3"):
        r.load_reserved(golden, folder)


def test_flagged_filing_is_left_out_and_counted(filings, golden):
    clauses, dropped = _real(filings, golden, flagged=lambda text: True)
    assert clauses == []
    assert dropped == {"flagged_filing": 1}


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ({"multiple": {"value": 2, "quote": "1.5x the original purchase price"}}, "failed_checks"),
        ({"multiple": {"value": 1.5, "quote": "1.5x of the price"}}, "failed_checks"),
        ({"multiple": None, "series": None}, "nothing_stated"),
    ],
)
def test_real_label_that_the_text_does_not_support_is_dropped(filings, golden, reply, reason):
    [clause], _ = _real(filings, golden)
    assert r.real_row(clause, json.dumps(reply)) == reason


def _label(filings, golden, tmp_path):
    out = tmp_path / "real.jsonl"
    claude = FakeClaude(lambda params: json.dumps(TARGET | {"participating": None}))
    r.label_real(
        claude,
        filings,
        r.load_reserved(golden),
        lambda s: len(s.split()),
        lambda t: False,
        40,
        0,
        out,
    )
    return out, claude


def test_label_real_writes_rows_without_a_seed_and_a_sheet_to_check(filings, golden, tmp_path):
    out, claude = _label(filings, golden, tmp_path)
    [row] = [json.loads(line) for line in out.read_text().splitlines()]
    assert row["target"] == TARGET
    assert (row["source"], row["seed"], row["document_id"]) == ("real", None, "edgar-new")
    assert claude.created[0][0]["params"]["model"] == r.LABEL_MODEL
    sheet = (tmp_path / "real.spot_check.csv").read_text()
    assert sheet.startswith("document_id,clause_type,text,label,correct,comment\nedgar-new,")


# Export


@pytest.fixture
def parts(tmp_path, filings, golden):
    synthetic, reworded = tmp_path / "sft.jsonl", tmp_path / "reworded.jsonl"
    export_sft(4, 99999, synthetic)
    r.reword(FakeClaude(_reword_everything), 4, 99999, 2, reworded)
    real, _ = _label(filings, golden, tmp_path)
    readme = tmp_path / "README.md"
    readme.write_text(README)
    return SimpleNamespace(
        synthetic=synthetic,
        reworded=reworded,
        real=real,
        out=tmp_path / "mixed" / "lora_a.jsonl",
        readme=readme,
        reserved=r.load_reserved(golden),
    )


def _export(p):
    return r.export_mixed(p.synthetic, p.reworded, p.real, p.out, p.reserved, p.readme)


def _check(p):
    r.check_readme(p.reworded, p.real, p.out, p.readme)


def _edit_first_row(path, **changes):
    first, *rest = path.read_text().splitlines()
    path.write_text("\n".join([json.dumps(json.loads(first) | changes), *rest]) + "\n")


def test_export_marks_every_row_and_the_readme_counts_match(parts):
    written = _export(parts)
    rows = [json.loads(line) for line in parts.out.read_text().splitlines()]
    totals = [sum(row["source"] == source for row in rows) for source in r.SOURCES]
    assert written == len(rows) == sum(totals)
    assert all(totals)
    readme = parts.readme.read_text()
    assert f"| **Total** | {totals[0]} | {totals[1]} | {totals[2]} |" in readme
    assert "- `edgar-new`" in readme
    assert readme.startswith("# Data\n") and readme.endswith("End.\n")
    _check(parts)


def test_check_fails_when_a_row_is_gone(parts):
    _export(parts)
    parts.out.write_text("".join(parts.out.read_text().splitlines(keepends=True)[1:]))
    with pytest.raises(ValueError, match="do not match"):
        _check(parts)


@pytest.mark.parametrize(
    ("part", "changes", "message"),
    [
        ("synthetic", {"seed": 100000}, "training seed must be in"),
        ("reworded", {"seed": 100000}, "training seed must be in"),
        ("reworded", {"seed": None}, "needs a seed"),
        ("synthetic", {"seed": True}, "needs a seed"),
        ("synthetic", {"document_id": ""}, "no document id"),
        ("real", {"document_id": "edgar-g1"}, "is a G1 or G3 filing"),
        ("real", {"document_id": "edgar-g3"}, "is a G1 or G3 filing"),
        ("real", {"document_sha256": r.text_hash(G1_TEXT)}, "same text"),
        ("real", {"document_sha256": None}, "needs a text hash"),
        ("real", {"seed": 5}, "needs a text hash and no seed"),
        ("real", {"source": "reworded"}, "may hold only real rows"),
    ],
)
def test_bad_row_stops_the_export_and_writes_nothing(parts, part, changes, message):
    _edit_first_row(getattr(parts, part), **changes)
    with pytest.raises(ValueError, match=message):
        _export(parts)
    assert not parts.out.exists()
    assert parts.readme.read_text() == README


def test_seed_99999_is_accepted(parts):
    _export(parts)
    seeds = {json.loads(line)["seed"] for line in parts.out.read_text().splitlines()}
    assert seeds == {99999, None}
