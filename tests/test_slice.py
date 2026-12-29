import json
import sqlite3
from decimal import Decimal
from functools import partial
from pathlib import Path

import httpx
import pytest
from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import ResponseHandlingException

from tarot import traces
from tarot.ingest.chunk import chunk
from tarot.ingest.index import index_chunks
from tarot.ingest.parse import Store, parse_and_store, parse_file
from tarot.llm import LlmClient, LlmError
from tarot.mcp_server.server import Deps
from tarot.policy import Policy, PolicyResult, PolicyServiceError, check_policy
from tarot.retention import Places, delete_document
from tarot.schemas import ChunkingVariant, DocumentSource, EdgarMetadata, Status
from tarot.schemas.reading import Claim, Orientation, Paragraph, RuleSource, Suit
from tarot.slice.__main__ import main
from tarot.slice.run import ClauseReading, Deal, run_slice

DEAL = Deal(exit_value=Decimal(10_000_000), invested=Decimal(2_000_000), ownership=Decimal("0.2"))
FULL_TRACE = ["extract", "score", "payout", "fact_sheet", "compose"]


def quoted(value: object, quote: str) -> dict[str, object]:
    return {"value": value, "quote": quote}


ONE_X = "Section 4.1 Liquidation. Series A Preferred Stock receives one times and no more."
ONE_X_REPLY = {
    "series": "Series A",
    "multiple": quoted(1, "one times"),
    "participating": quoted(False, "and no more"),
}


def allow_all(text: str, policy: Policy) -> PolicyResult:
    return PolicyResult(policy=policy, score=0.1, threshold=0.5)


class FilingWithFakeModel:
    def __init__(self, tmp_path: Path, replies: dict[str, object], *sections: str) -> None:
        self.runs = tmp_path / "runs"
        self.on_model_call = lambda: None
        path = tmp_path / "d.txt"
        path.write_text("ARTICLE IV\n" + "\n\n".join(sections) + "\n")
        self.deps = Deps(
            store=Store(tmp_path / "tarot.db"),
            qdrant=QdrantClient(":memory:"),
            embed=lambda texts: [[1.0, 0.0] for _ in texts],
            count_tokens=lambda text: len(text.split()),
            variant=ChunkingVariant.C1,
            upload_dir=tmp_path,
            check_policy=allow_all,
            runs=self.runs,
        )
        parsed, _ = parse_and_store(self.deps.store, path, "d", DocumentSource.UPLOAD)
        chunks = chunk(parsed, self.deps.variant, self.deps.count_tokens)
        index_chunks(self.deps.qdrant, chunks, self.deps.embed, {})

        def handler(request: httpx.Request) -> httpx.Response:
            self.on_model_call()
            block = json.loads(request.content)["messages"][1]["content"]
            reply = next((r for marker, r in replies.items() if marker in block), {})
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(reply)}}]}
            )

        self.client = LlmClient(httpx.Client(transport=httpx.MockTransport(handler)))

    def run(self, *, run_id="r1", deal=DEAL, **options):
        return run_slice(
            "d",
            run_id,
            self.deps,
            self.client,
            deal=deal,
            runs=self.runs,
            **options,
        )

    def steps(self, run_id="r1"):
        return [record.step for record in traces.read(run_id, self.runs)]


def text_of(paragraph):
    return " ".join(claim.text for claim in paragraph.claims)


def test_a_benchmark_clause_gets_an_upright_card_and_a_verified_paragraph(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    (reading,) = filing.run()

    sheet = reading.sheet
    assert sheet.rule_result.score == 20
    assert sheet.rule_result.fired == (("LP-BASE", 20),)
    assert (sheet.card.suit, sheet.card.rank) == (Suit.pentacles, 2)
    assert sheet.card.orientation is Orientation.upright
    assert sheet.payout.payouts == {"Series A": Decimal(2_000_000), "common": Decimal(8_000_000)}
    assert "The risk score is 20." in text_of(reading.paragraph)
    assert reading.notes == ()
    assert filing.steps() == FULL_TRACE


TWO_X = (
    "Section 4.2 Liquidation Preference. "
    "Series A gets two times, then participates with the common."
)
TWO_X_REPLY = {
    "series": "Series A",
    "multiple": quoted(2, "two times"),
    "participating": quoted(True, "participates with the common"),
}


def test_a_predatory_clause_gets_a_reversed_card_and_a_higher_payout(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {"two times": TWO_X_REPLY}, TWO_X)

    (reading,) = filing.run()

    sheet = reading.sheet
    assert sheet.rule_result.fired == (("LP-BASE", 20), ("LP-MULT", 30), ("LP-PART", 20))
    assert (sheet.card.rank, sheet.card.orientation) == (7, Orientation.reversed)
    assert sheet.payout.payouts["Series A"] == Decimal(5_200_000)
    assert sheet.payout.benchmark_payouts["Series A"] == Decimal(2_000_000)
    assert "The risk score is 70." in text_of(reading.paragraph)
    assert filing.steps() == FULL_TRACE


BAD_QUOTE_REPLY = ONE_X_REPLY | {"multiple": quoted(1, "not in the section")}


@pytest.mark.parametrize(
    ("replies", "status"),
    [
        ({}, "missing_evidence"),
        ({"one times": ONE_X_REPLY, "two times": TWO_X_REPLY}, "conflict_detected"),
        ({"one times": BAD_QUOTE_REPLY}, "needs_review"),
    ],
)
def test_a_clause_that_is_not_ok_stops_after_extraction(tmp_path, replies, status):
    filing = FilingWithFakeModel(tmp_path, replies, ONE_X, TWO_X)

    (reading,) = filing.run()

    assert reading.status == status
    assert (reading.sheet, reading.paragraph) == (None, None)
    (record,) = traces.read("r1", filing.runs)
    assert (record.step, record.status) == ("extract", status)


def test_the_trace_of_a_conflict_holds_both_values_and_spans(tmp_path):
    replies = {"one times": ONE_X_REPLY, "two times": TWO_X_REPLY}
    filing = FilingWithFakeModel(tmp_path, replies, ONE_X, TWO_X)

    filing.run()

    (record,) = traces.read("r1", filing.runs)
    text = filing.deps.store.get("d").text
    [multiple] = [c for c in record.output["conflicts"] if c["attribute"] == "multiple"]
    assert [(v, text[s["start"] : s["end"]]) for v, s in multiple["pairs"]] == [
        (1.0, "one times"),
        (2.0, "two times"),
    ]


@pytest.mark.parametrize(
    ("reply", "reason", "steps"),
    [
        ({"multiple": quoted(1, "one times")}, "null participating", ["extract", "score"]),
        (
            ONE_X_REPLY | {"series": "Common"},
            "must not be blank or common",
            ["extract", "score", "payout", "fact_sheet"],
        ),
    ],
)
def test_an_ok_clause_that_cannot_be_read_needs_review(tmp_path, reply, reason, steps):
    section = ONE_X + " Common is paid last."
    filing = FilingWithFakeModel(tmp_path, {"one times": reply}, section)

    (reading,) = filing.run()

    assert reading.status == "needs_review"
    assert (reading.sheet, reading.paragraph) == (None, None)
    assert reason in reading.notes[-1]
    assert filing.steps() == steps
    last = traces.read("r1", filing.runs)[-1]
    assert last.status == "needs_review"
    assert reason in last.output["error"]


CUMULATIVE = ONE_X + " It includes cumulative dividends."
CUMULATIVE_REPLY = ONE_X_REPLY | {
    "dividends_included": quoted("cumulative", "cumulative dividends")
}


def test_a_refused_payout_keeps_the_score_and_card(tmp_path):
    reason = "cumulative dividends need an accrued amount"
    filing = FilingWithFakeModel(tmp_path, {"one times": CUMULATIVE_REPLY}, CUMULATIVE)

    (reading,) = filing.run()

    assert (reading.status, reading.sheet.rule_result.score) == ("ok", 30)
    assert reading.sheet.payout is None
    assert reading.paragraph is not None
    assert reason in reading.notes[0]
    assert filing.steps() == FULL_TRACE
    refused = traces.read("r1", filing.runs)[2]
    assert refused.status == "needs_review"
    assert reason in refused.output["error"]


def test_an_impossible_deal_is_refused_with_the_field_named(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    (reading,) = filing.run(deal=DEAL._replace(ownership=Decimal("1.5")))

    assert reading.sheet.payout is None
    assert reading.notes == ("Payout refused: ownership: Input should be less than or equal to 1",)


def test_without_a_deal_the_payout_is_skipped_and_said_so(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    (reading,) = filing.run(deal=None)

    assert reading.sheet.payout is None
    assert reading.notes == (
        "Payout skipped: exit value, invested amount and ownership are all needed",
    )
    assert filing.steps() == ["extract", "score", "fact_sheet", "compose"]


def test_four_bad_replies_fall_back_to_the_template(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)
    attempts = []

    def compose_wrong_score(sheet, failures):
        attempts.append(failures)
        source = RuleSource(rule_id="LP-BASE")
        return Paragraph(
            claims=(Claim(text="The risk score is 99.", source=source),), is_fallback=False
        )

    (reading,) = filing.run(compose=compose_wrong_score)

    assert len(attempts) == 4
    assert reading.paragraph.is_fallback is True
    assert "The risk score is 20." in text_of(reading.paragraph)
    assert "99" not in text_of(reading.paragraph)


@pytest.mark.parametrize(
    "error", [LlmError("the composer is down"), ValueError("the composer reply is not valid")]
)
def test_a_composer_that_raises_falls_back_to_the_template(tmp_path, error):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    def compose_raises(sheet, failures):
        raise error

    (reading,) = filing.run(compose=compose_raises)

    assert reading.paragraph.is_fallback is True
    assert "The risk score is 20." in text_of(reading.paragraph)
    record = traces.read("r1", filing.runs)[-1]
    assert (record.step, record.status) == ("compose", "ok")
    assert record.output["error"] == str(error)


def test_a_bug_in_the_composer_is_not_hidden(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    def compose_with_a_bug(sheet, failures):
        raise KeyError("a bug")

    with pytest.raises(KeyError, match="a bug"):
        filing.run(compose=compose_with_a_bug)


def test_the_same_inputs_give_the_same_reading(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {"two times": TWO_X_REPLY}, TWO_X)

    assert filing.run(run_id="r1") == filing.run(run_id="r2")

    first, second = (
        [r.model_dump(exclude={"run_id", "created_at"}) for r in traces.read(run, filing.runs)]
        for run in ("r1", "r2")
    )
    assert first == second


def test_an_unknown_document_is_an_error_that_names_it(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {}, ONE_X)

    with pytest.raises(ValueError, match="^unknown document_id 'nope'"):
        run_slice("nope", "r1", filing.deps, filing.client, runs=filing.runs)
    assert not filing.runs.exists()


def cli(filing, monkeypatch, *argv):
    monkeypatch.chdir(filing.runs.parent)
    main(
        ["--document-id", "d", "--run-id", "r1", *argv],
        deps_factory=lambda: filing.deps,
        client=filing.client,
    )


DEAL_ARGS = ["--exit-value", "10000000", "--invested", "2000000", "--ownership", "0.2"]


@pytest.mark.parametrize(
    ("replies", "expected"),
    [
        ({}, ["Not found / Needs review"]),
        ({"one times": BAD_QUOTE_REPLY}, ["Needs manual review"]),
        (
            {"one times": ONE_X_REPLY, "two times": TWO_X_REPLY},
            ["Conflict", 'multiple: 1.0 "one times"', '| 2.0 "two times"', "Which value governs?"],
        ),
    ],
)
def test_the_cli_shows_no_score_or_card_for_a_clause_that_is_not_ok(
    tmp_path, monkeypatch, capsys, replies, expected
):
    filing = FilingWithFakeModel(tmp_path, replies, ONE_X, TWO_X)

    cli(filing, monkeypatch, *DEAL_ARGS)

    out = capsys.readouterr().out
    for text in expected:
        assert text in out
    assert "Score" not in out
    assert "Card" not in out


def test_document_text_cannot_send_control_codes_to_the_terminal(tmp_path, monkeypatch, capsys):
    hostile = "two times\x1b[J"
    replies = {
        "one times": ONE_X_REPLY,
        "two": TWO_X_REPLY | {"multiple": quoted(2, hostile)},
    }
    filing = FilingWithFakeModel(tmp_path, replies, ONE_X, TWO_X.replace("two times", hostile))

    cli(filing, monkeypatch)

    out = capsys.readouterr().out
    assert "Which value governs?" in out
    assert "\x1b" not in out


@pytest.mark.parametrize("given", [DEAL_ARGS[:2], DEAL_ARGS[2:]])
def test_the_cli_skips_the_payout_when_a_deal_number_is_missing(
    tmp_path, monkeypatch, capsys, given
):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    cli(filing, monkeypatch, *given)

    out = capsys.readouterr().out
    assert "Payout skipped" in out
    assert "Payout:" not in out


def test_the_cli_exits_with_a_clear_message_for_an_unknown_document(tmp_path, monkeypatch):
    filing = FilingWithFakeModel(tmp_path, {}, ONE_X)

    with pytest.raises(SystemExit, match="^error: unknown document_id 'nope'"):
        cli(filing, monkeypatch, "--document-id", "nope")


def test_the_cli_exits_with_a_clear_message_when_the_model_is_down(tmp_path, monkeypatch):
    filing = FilingWithFakeModel(tmp_path, {}, ONE_X)
    filing.client = LlmClient(
        httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    )

    with pytest.raises(SystemExit, match="^error: LLM request to .* failed"):
        cli(filing, monkeypatch)


@pytest.mark.parametrize("bad", [["--run-id", "../x"], ["--exit-value", "lots"]])
def test_the_cli_rejects_bad_arguments_before_doing_any_work(tmp_path, monkeypatch, capsys, bad):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    with pytest.raises(SystemExit, match="^2$"):
        cli(filing, monkeypatch, *bad)

    assert f"argument {bad[0]}: invalid" in capsys.readouterr().err
    assert not filing.runs.exists()


SAME_TERMS_UNNAMED = (
    "Section 4.2 Liquidation Preference. Holders receive 1.0 times and shall not participate "
    "further."
)
SAME_TERMS_UNNAMED_REPLY = {
    "multiple": quoted(1, "1.0 times"),
    "participating": quoted(False, "shall not participate further"),
}


@pytest.mark.parametrize(
    ("other", "other_reply", "scores", "is_unnamed"),
    [
        (
            TWO_X.replace("Series A", "Series B"),
            {"two times": TWO_X_REPLY | {"series": "Series B"}},
            [20, 70],
            False,
        ),
        (SAME_TERMS_UNNAMED, {"1.0 times": SAME_TERMS_UNNAMED_REPLY}, [20, 20], True),
    ],
)
def test_one_set_of_deal_numbers_is_not_applied_to_two_clauses(
    tmp_path, other, other_reply, scores, is_unnamed
):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY} | other_reply, ONE_X, other)

    readings = filing.run()

    assert [r.sheet.rule_result.score for r in readings] == scores
    for reading in readings:
        assert reading.sheet.payout is None
        assert any("the deal numbers do not say which" in note for note in reading.notes)
        assert any("without naming a series" in note for note in reading.notes) == is_unnamed
    assert "payout" not in filing.steps()


def test_an_unnamed_clause_that_contradicts_a_named_one_stops_both_scores(tmp_path):
    other = "Section 4.2 Liquidation Preference. Holders receive two times their price."
    replies = {"one times": ONE_X_REPLY, "two times": {"multiple": quoted(2, "two times")}}
    filing = FilingWithFakeModel(tmp_path, replies, ONE_X, other)

    readings = filing.run()

    assert [(r.clause.series, r.status) for r in readings] == [
        ("Series A", Status.needs_review),
        (None, Status.needs_review),
    ]
    assert [r.sheet for r in readings] == [None, None]
    assert filing.steps() == ["extract", "extract"]


def test_reusing_a_run_id_adds_to_its_trace(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    assert filing.run() == filing.run()

    assert filing.steps() == FULL_TRACE * 2


@pytest.mark.parametrize(
    "error",
    [
        ModuleNotFoundError("No module named 'torch'"),
        RuntimeError("no MPS or CUDA device"),
        ValueError("'c9' is not a valid ChunkingVariant"),
        OSError("no cached model files"),
        sqlite3.OperationalError("unable to open database file"),
    ],
)
def test_the_cli_exits_with_a_clear_message_when_it_cannot_start(error):
    def deps_factory():
        raise error

    with pytest.raises(SystemExit, match=f"^error: cannot start: {error}"):
        main(["--document-id", "d", "--run-id", "r1"], deps_factory=deps_factory)


def test_the_cli_exits_with_a_clear_message_when_the_index_is_down(tmp_path, monkeypatch):
    filing = FilingWithFakeModel(tmp_path, {}, ONE_X)

    def refuse(*args, **kwargs):
        raise ResponseHandlingException(ConnectionError("connection refused"))

    monkeypatch.setattr(filing.deps.qdrant, "query_points", refuse)

    with pytest.raises(SystemExit, match="^error: search index unavailable: .*refused"):
        cli(filing, monkeypatch)


def test_conflict_quotes_come_from_the_text_that_was_read(tmp_path, monkeypatch, capsys):
    replies = {"one times": ONE_X_REPLY, "two times": TWO_X_REPLY}
    filing = FilingWithFakeModel(tmp_path, replies, ONE_X, TWO_X)

    def ingest_a_new_version():
        path = tmp_path / "d.txt"
        path.write_text("A new first line.\n" + ONE_X + "\n\n" + TWO_X + "\n")
        parse_and_store(filing.deps.store, path, "d", DocumentSource.UPLOAD)

    filing.on_model_call = ingest_a_new_version

    cli(filing, monkeypatch)

    assert 'multiple: 1.0 "one times"' in (out := capsys.readouterr().out)
    assert '| 2.0 "two times"' in out


def test_a_conflict_reading_survives_a_json_round_trip(tmp_path):
    replies = {"one times": ONE_X_REPLY, "two times": TWO_X_REPLY}
    filing = FilingWithFakeModel(tmp_path, replies, ONE_X, TWO_X)

    (reading,) = filing.run()

    assert [quote for _, quote in reading.conflict_quotes][:2] == ["one times", "two times"]
    assert ClauseReading.model_validate(reading.model_dump()) == reading
    assert ClauseReading.model_validate_json(reading.model_dump_json()) == reading


@pytest.mark.parametrize("refused", [Policy.legal_advice, Policy.alarmism])
def test_text_that_either_output_policy_flags_is_withheld(tmp_path, refused):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)
    filing.deps.check_policy = lambda text, policy: PolicyResult(
        policy=policy, score=0.5 if policy is refused else 0.49, threshold=0.5
    )

    (reading,) = filing.run()

    assert reading.paragraph is None
    assert reading.sheet.rule_result.score == 20
    assert reading.notes == ("Paragraph withheld: the template failed the policy check",)
    record = traces.read("r1", filing.runs)[-1]
    assert (record.step, record.status) == ("compose", "needs_review")
    assert f"{refused} score 0.5, threshold 0.5" in record.output["error"]


def test_text_the_policy_refused_once_is_never_released_by_asking_again(tmp_path):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)
    scores = iter([0.9])
    filing.deps.check_policy = lambda text, policy: PolicyResult(
        policy=policy, score=next(scores, 0.1), threshold=0.5
    )

    (reading,) = filing.run()

    assert reading.paragraph is None
    assert reading.notes == ("Paragraph withheld: the template failed the policy check",)


def compose_raises(sheet, failures):
    raise LlmError("the composer is down")


@pytest.mark.parametrize("options", [{}, {"compose": compose_raises}])
def test_a_policy_service_that_is_down_withholds_only_the_paragraph(tmp_path, options):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    def service_down(text, policy):
        raise PolicyServiceError("connection refused")

    filing.deps.check_policy = service_down

    (reading,) = filing.run(**options)

    assert reading.paragraph is None
    assert reading.sheet.rule_result.score == 20
    assert reading.notes == ("Paragraph withheld: policy check unavailable",)
    record = traces.read("r1", filing.runs)[-1]
    assert (record.step, record.status) == ("compose", "needs_review")
    assert "connection refused" in record.output["error"]


def real_check_policy_answering(answer):
    def handler(request: httpx.Request) -> httpx.Response:
        top = [{"token": answer, "logprob": -0.01}]
        choice = {"logprobs": {"content": [{"top_logprobs": top}]}}
        return httpx.Response(200, json={"choices": [choice]})

    return partial(check_policy, http=httpx.Client(transport=httpx.MockTransport(handler)))


HEADER = "Clause: d/liquidation_preference/1 | Series: Series A | Status: ok"


def test_the_cli_prints_the_row_card_payout_and_verified_paragraph(tmp_path, monkeypatch, capsys):
    filing = FilingWithFakeModel(tmp_path, {"two times": TWO_X_REPLY}, TWO_X)
    filing.deps.check_policy = real_check_policy_answering("no")

    cli(filing, monkeypatch, *DEAL_ARGS)

    *rows, paragraph = capsys.readouterr().out.splitlines()
    assert rows == [
        HEADER,
        "Terms: multiple=2.0, participating=True",
        "Score: 70 | Card: 7 of Pentacles, reversed",
        "Payout: Series A 5200000.000000 (benchmark 2000000.000000), "
        "common 4800000.000000 (benchmark 8000000.000000)",
    ]
    assert paragraph.startswith("This clause draws the 7 of Pentacles, reversed. The risk score")
    assert "The liquidation preference is 2x the original issue price." in paragraph
    assert filing.steps() == FULL_TRACE


def test_the_cli_prints_the_row_and_card_but_no_paragraph_the_policy_refuses(
    tmp_path, monkeypatch, capsys
):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)
    filing.deps.check_policy = real_check_policy_answering("yes")

    cli(filing, monkeypatch)

    assert capsys.readouterr().out.splitlines() == [
        HEADER,
        "Terms: multiple=1.0, participating=False",
        "Score: 20 | Card: 2 of Pentacles, upright",
        "Payout skipped: exit value, invested amount and ownership are all needed",
        "Paragraph withheld: the template failed the policy check",
    ]


@pytest.mark.parametrize(
    ("seniority", "phrase", "is_simulated"),
    [
        ("senior_to_common", "senior to the common", True),
        ("senior_to_prior_preferred", "senior to the Series B Preferred", False),
        ("pari_passu_with_preferred", "pari passu with the Series B Preferred", False),
        ("junior_to_prior_preferred", "junior to the Series B Preferred", False),
    ],
)
def test_no_payout_is_simulated_when_other_preferred_stock_shares_the_exit(
    tmp_path, seniority, phrase, is_simulated
):
    reply = ONE_X_REPLY | {"seniority": quoted(seniority, phrase)}
    section = ONE_X + f" It is {phrase}."
    filing = FilingWithFakeModel(tmp_path, {"one times": reply}, section)

    (reading,) = filing.run()

    assert (reading.sheet.payout is not None) == is_simulated
    assert ("payout" in filing.steps()) == is_simulated
    assert any("other preferred stock" in note for note in reading.notes) != is_simulated
    assert reading.paragraph is not None


def delete_the_document(filing):
    deps = filing.deps
    return delete_document(Places(deps.store, deps.qdrant, deps.upload_dir, filing.runs), "d")


def test_a_document_deleted_during_the_reading_leaves_no_trace(tmp_path, monkeypatch):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)
    filing.on_model_call = lambda: delete_the_document(filing)

    with pytest.raises(SystemExit, match="^error: document 'd' was deleted"):
        cli(filing, monkeypatch)

    assert not filing.runs.exists()


def test_a_document_deleted_after_the_first_steps_leaves_no_trace(tmp_path, monkeypatch):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    def deleted_meanwhile(text, policy):
        delete_the_document(filing)
        return allow_all(text, policy)

    filing.deps.check_policy = deleted_meanwhile

    with pytest.raises(SystemExit, match="^error: document 'd' was deleted"):
        cli(filing, monkeypatch)

    assert list(filing.runs.iterdir()) == []


def test_a_document_whose_deletion_is_not_finished_gets_no_new_trace(tmp_path, monkeypatch):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    def down(name):
        raise ResponseHandlingException(ConnectionError("connection refused"))

    def deleted_while_the_index_is_down(text, policy):
        with monkeypatch.context() as patch:
            patch.setattr(filing.deps.qdrant, "collection_exists", down)
            assert delete_the_document(filing).status == "deletion not finished"
        assert filing.deps.store.get("d") is not None
        return allow_all(text, policy)

    filing.deps.check_policy = deleted_while_the_index_is_down

    with pytest.raises(SystemExit, match="^error: document 'd' was deleted"):
        cli(filing, monkeypatch)

    assert list(filing.runs.iterdir()) == []


@pytest.mark.parametrize(("new_text", "is_refused"), [(ONE_X, False), (TWO_X, True)])
def test_a_document_deleted_and_uploaded_again_during_the_reading(
    tmp_path, monkeypatch, new_text, is_refused
):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)

    def replaced():
        delete_the_document(filing)
        path = tmp_path / "d.txt"
        path.write_text(f"ARTICLE IV\n{new_text}\n")
        parse_and_store(filing.deps.store, path, "d", DocumentSource.UPLOAD)

    filing.on_model_call = replaced

    if is_refused:
        with pytest.raises(SystemExit, match="^error: document 'd' was deleted"):
            cli(filing, monkeypatch)
        assert not filing.runs.exists()
    else:
        cli(filing, monkeypatch)
        assert filing.steps() == ["extract", "score", "fact_sheet", "compose"]


def test_a_filing_is_read_and_traced_as_before(tmp_path, monkeypatch):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)
    edgar = EdgarMetadata(
        cik="0001234567",
        accession_number="0001234567-20-000001",
        company_name="Acme",
        form_type="8-K",
        filing_date="2020-01-01",
        exhibit="EX-3.1",
    )
    filing.deps.store.put(parse_file(tmp_path / "d.txt", "d", DocumentSource.EDGAR, edgar))
    monkeypatch.setattr(filing.deps.store, "writing", None)

    cli(filing, monkeypatch, *DEAL_ARGS)

    assert filing.steps() == FULL_TRACE


@pytest.mark.parametrize("is_damaged", [False, True])
def test_a_run_id_of_another_document_is_refused(tmp_path, monkeypatch, is_damaged):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)
    path = tmp_path / "e.txt"
    path.write_text("ARTICLE IV\n" + ONE_X + "\n")
    parse_and_store(filing.deps.store, path, "e", DocumentSource.UPLOAD)
    cli(filing, monkeypatch, "--document-id", "e")
    trace = filing.runs / "r1/trace.jsonl"
    if is_damaged:
        trace.write_bytes(trace.read_bytes().splitlines()[0][:-9])
    before = trace.read_bytes()
    filing.on_model_call = lambda: pytest.fail("the model was asked")

    with pytest.raises(SystemExit, match="^error: run 'r1' belongs to another document"):
        cli(filing, monkeypatch)

    assert trace.read_bytes() == before


def test_a_document_can_use_its_own_run_again(tmp_path, monkeypatch):
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, ONE_X)
    cli(filing, monkeypatch, *DEAL_ARGS)
    cli(filing, monkeypatch, *DEAL_ARGS)
    assert filing.steps() == FULL_TRACE * 2
