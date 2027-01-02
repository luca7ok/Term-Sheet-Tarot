import gc
import json
import re
import runpy
import shutil
import sqlite3
import threading
import time
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import anyio
import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from test_slice import (
    BAD_QUOTE_REPLY,
    ONE_X,
    ONE_X_REPLY,
    TWO_X,
    TWO_X_REPLY,
    FilingWithFakeModel,
)

from tarot import traces
from tarot.api.app import create_app
from tarot.ingest.parse import PAGE_IMAGE_FOLDER, PDF_PARSER_VERSION, Store
from tarot.llm import LlmClient, LlmError
from tarot.policy import PolicyResult, PolicyServiceError
from tarot.retention import Places, append_trace, delete_document, expire_uploads
from tarot.schemas import FileType, Page, PageEngine, Span, Status, TraceRecord
from tarot.schemas.base import sha256_hex
from tarot.schemas.ocr import Comparison, OcrReading


def fake_deps(folder, replies):
    """A factory, because sqlite must be opened on the API's worker thread."""

    def factory():
        folder.mkdir(exist_ok=True)
        filing = FilingWithFakeModel(folder, replies, "Unused seed document.")
        filing.deps.llm = filing.client
        filing.deps.upload_dir = folder / "uploads"
        return filing.deps

    return factory


def make_client(tmp_path, replies=None, factory=None, **options):
    factory = factory or fake_deps(tmp_path / "data", replies or {"one times": ONE_X_REPLY})
    return TestClient(create_app(factory, **options), base_url="http://127.0.0.1")


def upload(client, content, name="sheet.txt", **options):
    return client.post("/api/uploads", files={"file": (name, content)}, **options)


def finished(client, run_id):
    for _ in range(500):
        state = client.get(f"/api/runs/{run_id}").json()
        if state["state"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("the run never ended")


def read(client, content, name="sheet.txt"):
    response = upload(client, content, name)
    assert response.status_code == 202, response.text
    return finished(client, response.json()["run_id"])


def test_an_upload_is_read_and_its_steps_come_from_the_trace(tmp_path):
    state = read(make_client(tmp_path), ONE_X)

    assert (state["state"], state["error"]) == ("done", None)
    assert [step["step"] for step in state["steps"]] == [
        "ingest_document",
        "extract",
        "score",
        "fact_sheet",
        "compose",
    ]
    result = state["result"]
    assert result["status"] == "ok"
    (reading,) = result["readings"]
    assert reading["status"] == "ok"
    assert reading["sheet"]["rule_result"]["score"] == 20
    assert reading["clause"]["evidence"]["multiple"]["quote"] == "one times"


def stored(tmp_path):
    """Files that uploads left behind. The fake's own seed document is not one."""
    uploads = tmp_path / "data" / "uploads"
    return sorted(uploads.rglob("*")) if uploads.is_dir() else []


def test_a_file_of_exactly_the_limit_is_accepted(tmp_path):
    client = make_client(tmp_path, max_bytes=len(ONE_X))

    assert read(client, ONE_X)["result"]["status"] == "ok"


@pytest.mark.parametrize(
    ("name", "content", "code", "message"),
    [
        ("sheet.txt", ONE_X + ".", 413, "larger than"),
        ("sheet.exe", ONE_X, 415, r"\.docx, \.htm, \.html, \.pdf, \.txt"),
        ("sheet", ONE_X, 415, "not accepted"),
        ("sheet.txt", "", 400, "is empty"),
    ],
)
def test_a_refused_upload_says_why_and_stores_nothing(tmp_path, name, content, code, message):
    client = make_client(tmp_path, max_bytes=len(ONE_X))

    response = upload(client, content, name)

    assert response.status_code == code
    assert re.search(message, response.json()["detail"])
    assert stored(tmp_path) == []


def test_an_oversized_body_without_a_length_is_cut_off_while_it_is_read(tmp_path):
    app = create_app(fake_deps(tmp_path / "data", {"one times": ONE_X_REPLY}), max_bytes=10)
    head = b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\n'
    chunks_read = 0
    index = 0
    status = None
    body = bytearray()

    async def receive():
        nonlocal chunks_read, index
        if index == 0:
            index += 1
            return {"type": "http.request", "body": head, "more_body": True}
        if index <= 1000:
            index += 1
            chunks_read += 1
            return {"type": "http.request", "body": b"x" * 1024, "more_body": True}
        return {"type": "http.request", "body": b"\r\n--b--\r\n", "more_body": False}

    async def send(message):
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            body.extend(message.get("body", b""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/uploads",
        "raw_path": b"/api/uploads",
        "query_string": b"",
        "headers": [
            (b"host", b"127.0.0.1"),
            (b"content-type", b"multipart/form-data; boundary=b"),
        ],
    }
    anyio.run(app, scope, receive, send)

    assert status == 413
    assert "larger than" in json.loads(body)["detail"]
    assert chunks_read < 1000


def test_a_name_with_a_path_is_stored_under_a_new_name_in_the_upload_folder(tmp_path):
    client = make_client(tmp_path)

    state = read(client, "not a pdf", "../../x.pdf")

    assert state["state"] == "failed"
    assert state["error"] == "The file is not a PDF file"
    (path,) = stored(tmp_path)
    assert re.fullmatch(r"[0-9a-f]{32}\.pdf", path.name)
    assert list(tmp_path.rglob("x.pdf")) == []


@pytest.mark.parametrize(
    ("replies", "status"),
    [
        ({}, "missing_evidence"),
        ({"one times": BAD_QUOTE_REPLY}, "needs_review"),
        ({"one times": ONE_X_REPLY, "two times": TWO_X_REPLY}, "conflict_detected"),
    ],
)
def test_a_clause_that_is_not_ok_has_its_status_and_no_score(tmp_path, replies, status):
    state = read(make_client(tmp_path, replies or {"nothing": {}}), f"{ONE_X}\n\n{TWO_X}")

    (reading,) = state["result"]["readings"]
    assert (reading["status"], reading["sheet"]) == (status, None)
    quotes = {quote for _, quote in reading["conflict_quotes"]}
    expected = {"one times", "and no more", "two times", "participates with the common"}
    assert quotes == (expected if status == "conflict_detected" else set())


def deps_with(tmp_path, change, replies=None):
    build = fake_deps(tmp_path / "data", replies or {"one times": ONE_X_REPLY})

    def factory():
        deps = build()
        change(deps)
        return deps

    return factory


def test_a_quarantined_upload_gives_the_policy_result_and_no_readings(tmp_path):
    def flag(deps):
        deps.check_policy = lambda text, policy: PolicyResult(
            policy=policy, score=0.9, threshold=0.5
        )

    state = read(make_client(tmp_path, factory=deps_with(tmp_path, flag)), ONE_X)

    result = state["result"]
    assert (state["state"], result["status"], result["readings"]) == ("done", "quarantined", [])
    assert result["policy"] == {"policy": "prompt_injection", "score": 0.9, "threshold": 0.5}
    assert [p.parent.name for p in stored(tmp_path) if p.is_file()] == ["quarantine"]


def test_a_refusal_of_the_ingest_tool_reaches_the_page_without_paths(tmp_path):
    def down(deps):
        def check(text, policy):
            raise PolicyServiceError("http://internal:8001 did not answer")

        deps.check_policy = check

    state = read(make_client(tmp_path, factory=deps_with(tmp_path, down)), ONE_X)

    assert state["state"] == "failed"
    assert state["error"] == (
        "Policy service unavailable: the upload was refused and nothing was stored"
    )
    assert stored(tmp_path) == []
    assert rows(tmp_path, "uploads") == 0


def rows(tmp_path, table):
    with sqlite3.connect(tmp_path / "data" / "tarot.db") as db:
        return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_a_policy_outage_keeps_an_identical_earlier_upload(tmp_path):
    checks = []

    def down_the_second_time(deps):
        def check(text, policy):
            checks.append(policy)
            if len([p for p in checks if p == "prompt_injection"]) > 1:
                raise PolicyServiceError("down")
            return PolicyResult(policy=policy, score=0.1, threshold=0.5)

        deps.check_policy = check

    client = make_client(tmp_path, factory=deps_with(tmp_path, down_the_second_time))
    first = read(client, ONE_X)
    (kept,) = stored(tmp_path)

    assert read(client, ONE_X)["state"] == "failed"

    assert stored(tmp_path) == [kept]
    assert (rows(tmp_path, "uploads"), rows(tmp_path, "documents")) == (1, 2)  # one is the seed
    assert client.get(f"/api/runs/{first['run_id']}").json() == first


def delete_it(places, document_id):
    assert delete_document(places, document_id).status == "deleted"


def expire_it(places, document_id):
    assert expire_uploads(places, datetime.now(UTC) + timedelta(days=31)).deleted == 1


def remove_the_file_only(places, document_id):
    for path in places.upload_dir.iterdir():
        path.unlink()


def remove_the_trace_only(places, document_id):
    shutil.rmtree(places.runs)


@pytest.mark.parametrize(
    "remove", [delete_it, expire_it, remove_the_file_only, remove_the_trace_only]
)
def test_the_quotes_of_a_document_that_is_gone_are_not_served(tmp_path, remove):
    held = []
    client = make_client(tmp_path, factory=deps_with(tmp_path, held.append))
    state = read(client, ONE_X)
    (deps,) = held
    places = Places(Store(tmp_path / "data" / "tarot.db"), deps.qdrant, deps.upload_dir, deps.runs)

    remove(places, state["result"]["document_id"])
    response = client.get(f"/api/runs/{state['run_id']}")

    assert response.status_code == 404
    assert "deleted or has expired" in response.json()["detail"]
    assert "one times" not in response.text
    assert "Unknown run" in client.get(f"/api/runs/{state['run_id']}").json()["detail"]


def test_a_search_index_that_is_down_during_ingestion_is_named(tmp_path):
    def down(deps):
        deps.qdrant = QdrantClient(url="http://127.0.0.1:1", check_compatibility=False)

    state = read(make_client(tmp_path, factory=deps_with(tmp_path, down)), ONE_X)

    assert (state["state"], state["error"]) == ("failed", "The search index is unavailable")


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("blank.txt", " \n\t\n"),
        ("empty.html", "<html><head><title></title></head><body><p>&nbsp;</p></body></html>"),
    ],
)
def test_a_document_without_text_is_refused(tmp_path, name, content):
    state = read(make_client(tmp_path), content, name)

    assert (state["state"], state["error"]) == ("failed", "The file contains no text")


def test_a_refusal_before_the_upload_is_recorded_leaves_no_file(tmp_path):
    def unreadable(deps):
        deps.store.db.execute("DROP TABLE documents")

    state = read(make_client(tmp_path, factory=deps_with(tmp_path, unreadable)), ONE_X)

    assert state["state"] == "failed"
    assert str(tmp_path) not in state["error"]
    assert stored(tmp_path) == []


def test_a_model_that_is_down_ends_the_run_with_an_error(tmp_path):
    def down(deps):
        def refuse(request):
            raise httpx.ConnectError("refused", request=request)

        deps.llm = LlmClient(httpx.Client(transport=httpx.MockTransport(refuse)))

    state = read(make_client(tmp_path, factory=deps_with(tmp_path, down)), ONE_X)

    assert (state["state"], state["result"]) == ("failed", None)
    assert state["error"] == "The model service is unavailable, so the term sheet was not read"
    assert [step["step"] for step in state["steps"]] == ["ingest_document"]


def _retains_bytes(root, length, prefix, suffix):
    seen = set()
    stack = [root]
    while stack:
        obj = stack.pop()
        obj_id = id(obj)
        if obj_id in seen:
            continue
        seen.add(obj_id)
        if type(obj) is bytes:
            if len(obj) == length and obj.startswith(prefix) and obj.endswith(suffix):
                return True
            continue
        if isinstance(obj, type | types.ModuleType):
            continue
        if isinstance(obj, types.FrameType):
            stack.extend(obj.f_locals.values())
            continue
        if isinstance(obj, types.TracebackType):
            stack.extend((obj.tb_frame, obj.tb_next))
            continue
        stack.extend(gc.get_referents(obj))
    return False


def _startup_failure():
    raise RuntimeError("no GPU at /private/models")


@pytest.mark.parametrize(
    ("name", "factory", "expected_error"),
    [
        ("sheet.pdf", None, "The file is not a PDF file"),
        (
            "sheet.txt",
            _startup_failure,
            "The server could not start: a required service or file is not available",
        ),
    ],
)
def test_a_failed_job_does_not_retain_the_upload_bytes(tmp_path, name, factory, expected_error):
    client = make_client(tmp_path, factory=factory)
    prefix = b"TAROT-FAIL-PREFIX-"
    suffix = b"-TAROT-FAIL-SUFFIX"
    length = len(prefix) + 4096 + len(suffix)

    state = read(client, prefix + b"q" * 4096 + suffix, name)
    # Flush the single-threaded worker so the failed future's done callback has returned.
    read(client, ONE_X)
    gc.collect()

    assert (state["state"], state["error"]) == ("failed", expected_error)
    assert client.get(f"/api/runs/{state['run_id']}").json() == state
    assert not _retains_bytes(client.app, length, prefix, suffix)


def test_a_server_that_cannot_start_ends_the_run_with_an_error(tmp_path):
    def factory():
        raise RuntimeError("no GPU at /private/models")

    state = read(make_client(tmp_path, factory=factory), ONE_X)

    assert (state["state"], state["steps"]) == ("failed", [])
    assert state["error"].startswith("The server could not start")
    assert "/private" not in state["error"]


def test_the_steps_that_ran_are_shown_while_the_run_goes_on(tmp_path):
    release = threading.Event()

    def slow(deps):
        answer = deps.llm.complete_json

        def wait(messages, schema):
            release.wait(10)
            return answer(messages, schema)

        deps.llm.complete_json = wait

    client = make_client(tmp_path, factory=deps_with(tmp_path, slow))
    run_id = upload(client, ONE_X).json()["run_id"]
    try:
        for _ in range(500):
            state = client.get(f"/api/runs/{run_id}").json()
            if state["steps"]:
                break
            time.sleep(0.01)
        assert state["state"] == "running"
        assert [step["step"] for step in state["steps"]] == ["ingest_document"]
        assert set(state["steps"][0]) == {"step", "clause_id", "status"}
        trace = tmp_path / "data" / "runs" / run_id / "trace.jsonl"
        written = trace.read_bytes()
        trace.write_bytes(written + b'{"run_id":')  # a line that is still being written
        assert client.get(f"/api/runs/{run_id}").json()["steps"] == state["steps"]
        trace.write_bytes(written)
    finally:
        release.set()
    assert finished(client, run_id)["state"] == "done"


@pytest.mark.parametrize(("run_id", "code"), [("unknown", 404), ("Not_A_Run", 422)])
def test_only_a_known_and_well_formed_run_id_is_answered(tmp_path, run_id, code):
    assert make_client(tmp_path).get(f"/api/runs/{run_id}").status_code == code


@pytest.mark.parametrize(
    ("headers", "code"),
    [
        ({"origin": "http://127.0.0.1:3000"}, 202),
        ({"origin": "http://localhost:3000"}, 202),
        ({"origin": "https://example.com"}, 403),
        ({"origin": "null"}, 403),
        ({"host": "example.com"}, 400),
    ],
)
def test_only_local_pages_can_call_the_api(tmp_path, headers, code):
    client = make_client(tmp_path)

    response = upload(client, ONE_X, headers=headers)

    assert response.status_code == code
    if code == 202:
        finished(client, response.json()["run_id"])


def test_the_server_binds_to_localhost_only(monkeypatch):
    bound = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: bound.update(options))

    runpy.run_module("tarot.api", run_name="__main__")

    assert bound == {"host": "127.0.0.1", "port": 8010}


SPEC_CLAUSE = (
    "Section 4.1 Liquidation. Series A Preferred Stock receives one and one-half times "
    "and participates with the common up to three times."
)
SPEC_CLAUSE_REPLY = {
    "series": "Series A",
    "multiple": {"value": 1.5, "quote": "one and one-half times"},
    "participating": {"value": True, "quote": "participates with the common"},
    "participation_cap_multiple": {"value": 3, "quote": "up to three times"},
}
SPEC_DEAL = (
    "Company: Acme, Inc.\n"
    "Round: Series A\n"
    "Investment Amount: $4,000,000 in new money\n"
    "Pre-Money Valuation: $16,000,000 on a fully diluted basis\n"
    "Post-Money Valuation: $20,000,000 at closing\n"
)
SPEC_DEAL_REPLY = {
    "company_name": [{"value": "Acme, Inc.", "quote": "Company: Acme, Inc."}],
    "round": [{"value": "Series A", "quote": "Round: Series A"}],
    "series": [{"value": "Series A", "quote": "Series A Preferred Stock"}],
    "invested": [{"value": "4000000", "quote": "Investment Amount: $4,000,000"}],
    "pre_money": [{"value": "16000000", "quote": "Pre-Money Valuation: $16,000,000"}],
    "post_money": [{"value": "20000000", "quote": "Post-Money Valuation: $20,000,000"}],
}
DEAL_ONLY_NO_VALUATION = (
    "Company: Acme, Inc.\nRound: Series A\nInvestment Amount: $4,000,000 in new money\n"
)
DEAL_NO_VALUATION_REPLY = {
    k: v for k, v in SPEC_DEAL_REPLY.items() if k not in ("pre_money", "post_money")
}


def payout_client(tmp_path, clause_replies=None, deal_reply=None):
    clause_replies = clause_replies or {"one and one-half": SPEC_CLAUSE_REPLY}
    deal_reply = SPEC_DEAL_REPLY if deal_reply is None else deal_reply

    def attach_router(deps):
        def handler(request):
            messages = json.loads(request.content)["messages"]
            if "numbers of the deal" in messages[0]["content"]:
                reply = deal_reply
            else:
                block = messages[1]["content"]
                reply = next((r for marker, r in clause_replies.items() if marker in block), {})
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(reply)}}]}
            )

        deps.llm = LlmClient(httpx.Client(transport=httpx.MockTransport(handler)))

    return make_client(tmp_path, factory=deps_with(tmp_path, attach_router))


def finished_deal(client, run_id):
    for _ in range(500):
        state = client.get(f"/api/runs/{run_id}/deal").json()
        if state["state"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("the deal numbers were never read")


def upload_with_deal(client, text=f"{SPEC_CLAUSE}\n\n{SPEC_DEAL}", *, extract_deal=True):
    state = read(client, text)
    assert state["state"] == "done"
    run_id = state["run_id"]
    clause_id = state["result"]["readings"][0]["clause"]["clause_id"]
    if extract_deal:
        deal_response = client.post(f"/api/runs/{run_id}/deal")
        assert deal_response.status_code == 202, deal_response.text
        assert finished_deal(client, run_id) == {"run_id": run_id, "state": "done", "error": None}
    return run_id, clause_id, state


def test_payout_context_without_deal_terms_reports_what_is_missing(tmp_path):
    client = payout_client(tmp_path)
    run_id, clause_id, _ = upload_with_deal(client, extract_deal=False)

    context = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id}).json()

    assert context["status"] == "missing_evidence"
    assert context["has_deal_terms"] is False
    assert context["missing"] == ["invested", "pre_money", "post_money"]
    assert context["min_exit"] is None
    assert context["max_exit"] is None
    post = client.post(
        f"/api/runs/{run_id}/payout", json={"clause_id": clause_id, "exit_value": "0"}
    )
    assert post.status_code == 200
    assert post.json()["status"] == "missing_evidence"
    assert post.json()["result"] is None


def test_payout_context_with_missing_valuation_reports_missing_fields(tmp_path):
    client = payout_client(tmp_path, deal_reply=DEAL_NO_VALUATION_REPLY)
    run_id, clause_id, _ = upload_with_deal(client, f"{SPEC_CLAUSE}\n\n{DEAL_ONLY_NO_VALUATION}")

    context = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id}).json()

    assert context["status"] == "missing_evidence"
    assert context["has_deal_terms"] is True
    assert context["missing"] == ["pre_money", "post_money"]
    assert context["reason"] == "the valuation is not stated"
    assert context["invested"] == "4000000"
    assert context["ownership"] is None


def test_payout_matches_spec_and_conserves_exit_at_ends_and_conversion_point(tmp_path):
    from decimal import Decimal
    from fractions import Fraction

    client = payout_client(tmp_path)
    run_id, clause_id, _ = upload_with_deal(client)
    context = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id}).json()
    assert context["status"] == "ok"
    assert context["currency"] == "USD"
    assert Decimal(context["invested"]) == Decimal("4000000")
    assert Decimal(context["ownership"]) == Decimal("0.2")
    assert Decimal(context["min_exit"]) == Decimal("0")
    assert Decimal(context["conversion_point"]) == Decimal("60000000")
    assert Decimal(context["benchmark_conversion_point"]) == Decimal("20000000")
    assert Decimal(context["max_exit"]) >= Decimal("60000000")
    assert Decimal(context["step"]) > 0

    trace_path = tmp_path / "data" / "runs" / run_id / "trace.jsonl"
    trace_before = trace_path.read_bytes()

    spec = client.post(
        f"/api/runs/{run_id}/payout", json={"clause_id": clause_id, "exit_value": "10000000"}
    )
    assert spec.status_code == 200
    body = spec.json()
    assert (body["status"], body["currency"]) == ("ok", "USD")
    assert body["result"] == {
        "exit_value": "10000000",
        "payouts": {"Series A": "6800000.000000", "common": "3200000.000000"},
        "benchmark_payouts": {"Series A": "4000000.000000", "common": "6000000.000000"},
        "difference": {"Series A": "2800000.000000", "common": "-2800000.000000"},
    }

    for exit_value in (
        context["min_exit"],
        context["benchmark_conversion_point"],
        context["conversion_point"],
        context["max_exit"],
    ):
        response = client.post(
            f"/api/runs/{run_id}/payout", json={"clause_id": clause_id, "exit_value": exit_value}
        )
        assert response.status_code == 200
        result = response.json()["result"]
        for key in ("payouts", "benchmark_payouts"):
            assert sum(Fraction(v) for v in result[key].values()) == Fraction(exit_value)

    assert trace_path.read_bytes() == trace_before


def test_payout_at_exit_zero_works_without_negative_zero(tmp_path):
    client = payout_client(tmp_path)
    run_id, clause_id, _ = upload_with_deal(client)

    response = client.post(
        f"/api/runs/{run_id}/payout", json={"clause_id": clause_id, "exit_value": "0"}
    )

    assert response.status_code == 200
    result = response.json()["result"]
    assert result == {
        "exit_value": "0",
        "payouts": {"Series A": "0.000000", "common": "0.000000"},
        "benchmark_payouts": {"Series A": "0.000000", "common": "0.000000"},
        "difference": {"Series A": "0.000000", "common": "0.000000"},
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"exit_value": "-1"},
        {"exit_value": "-0"},
        {"exit_value": "-0.000001"},
        {"exit_value": "+100"},
        {"exit_value": " 100 "},
        {"exit_value": "100_000"},
        {"exit_value": "1e6"},
        {"exit_value": "NaN"},
        {"exit_value": "Infinity"},
        {"exit_value": "-Infinity"},
        {"exit_value": "ten"},
        {"exit_value": ""},
        {"exit_value": "   "},
        {"exit_value": "1.0000001"},
        {"exit_value": "1000000000000000.000001"},
        {"exit_value": 10000000},
        {"exit_value": True},
        {"exit_value": None},
        {"exit_value": "10000000", "invested": "4000000"},
    ],
)
def test_payout_refuses_invalid_exit_value(tmp_path, payload):
    client = payout_client(tmp_path)
    run_id, clause_id, _ = upload_with_deal(client)

    response = client.post(f"/api/runs/{run_id}/payout", json={"clause_id": clause_id, **payload})

    assert response.status_code == 422


@pytest.mark.parametrize(
    "raw",
    [b'{"clause_id": "lp", "exit_value": NaN}', b'{"clause_id": "lp", "exit_value": Infinity}'],
)
def test_payout_refuses_non_standard_json_numbers(tmp_path, raw):
    client = payout_client(tmp_path)
    run_id, _, _ = upload_with_deal(client)

    response = client.post(
        f"/api/runs/{run_id}/payout",
        content=raw,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422


@pytest.mark.parametrize("endpoint", ["get_payout", "post_payout", "deal"])
def test_payout_for_deleted_document_is_not_served(tmp_path, endpoint):
    held = []

    def attach(deps):
        held.append(deps)

        def handler(request):
            messages = json.loads(request.content)["messages"]
            if "numbers of the deal" in messages[0]["content"]:
                reply = SPEC_DEAL_REPLY
            else:
                reply = SPEC_CLAUSE_REPLY
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(reply)}}]}
            )

        deps.llm = LlmClient(httpx.Client(transport=httpx.MockTransport(handler)))

    client = make_client(tmp_path, factory=deps_with(tmp_path, attach))
    run_id, clause_id, state = upload_with_deal(client)
    (deps,) = held
    places = Places(Store(tmp_path / "data" / "tarot.db"), deps.qdrant, deps.upload_dir, deps.runs)
    delete_it(places, state["result"]["document_id"])

    if endpoint == "get_payout":
        resp = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id})
    elif endpoint == "post_payout":
        resp = client.post(
            f"/api/runs/{run_id}/payout", json={"clause_id": clause_id, "exit_value": "10000000"}
        )
    else:
        resp = client.post(f"/api/runs/{run_id}/deal")

    assert resp.status_code == 404
    assert "deleted or has expired" in resp.json()["detail"]
    follow_up = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id})
    assert "Unknown run" in follow_up.json()["detail"]


def test_payout_for_unknown_clause_or_run_returns_404(tmp_path):
    client = payout_client(tmp_path)
    run_id, _, _ = upload_with_deal(client)

    assert (
        client.get(f"/api/runs/{run_id}/payout", params={"clause_id": "missing"}).status_code == 404
    )
    assert client.get("/api/runs/unknown/payout", params={"clause_id": "lp-1"}).status_code == 404
    assert client.post("/api/runs/unknown/deal").status_code == 404


def test_payout_honors_user_supplied_deal_term_and_foreign_currency(tmp_path):
    from tarot.retention import append_trace
    from tarot.schemas import TraceRecord

    eur_deal = (
        "Company: Acme, Inc.\nRound: Series A\nInvestment Amount: EUR 4,000,000 in new money\n"
    )
    eur_reply = {
        "company_name": [{"value": "Acme, Inc.", "quote": "Company: Acme, Inc."}],
        "round": [{"value": "Series A", "quote": "Round: Series A"}],
        "series": [{"value": "Series A", "quote": "Series A Preferred Stock"}],
        "invested": [{"value": "4000000", "quote": "Investment Amount: EUR 4,000,000"}],
    }
    client = payout_client(tmp_path, deal_reply=eur_reply)
    run_id, clause_id, state = upload_with_deal(client, f"{SPEC_CLAUSE}\n\n{eur_deal}")
    trace_path = tmp_path / "data" / "runs" / run_id / "trace.jsonl"
    last = json.loads(trace_path.read_text().splitlines()[-1])
    store = Store(tmp_path / "data" / "tarot.db")
    append_trace(
        store,
        TraceRecord(
            run_id=run_id,
            document_id=state["result"]["document_id"],
            clause_id=None,
            step="supply_deal_term",
            status="ok",
            input={"name": "pre_money", "value": "16000000", "currency": "EUR"},
            output={},
            created_at=datetime.now(UTC),
            text_sha256=last["text_sha256"],
        ),
        tmp_path / "data" / "runs",
    )

    context = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id}).json()
    payout = client.post(
        f"/api/runs/{run_id}/payout", json={"clause_id": clause_id, "exit_value": "10000000"}
    ).json()

    assert (context["status"], context["currency"]) == ("ok", "EUR")
    assert payout["currency"] == "EUR"
    assert payout["result"]["payouts"] == {
        "Series A": "6800000.000000",
        "common": "3200000.000000",
    }


def test_deal_and_payout_endpoints_refuse_quarantined_run(tmp_path):
    def flag(deps):
        deps.check_policy = lambda text, policy: PolicyResult(
            policy=policy, score=0.9, threshold=0.5
        )

    client = make_client(tmp_path, factory=deps_with(tmp_path, flag))
    state = read(client, ONE_X)
    run_id = state["run_id"]

    assert client.post(f"/api/runs/{run_id}/deal").status_code == 409
    assert client.get(f"/api/runs/{run_id}/payout", params={"clause_id": "lp-1"}).status_code == 409
    assert (
        client.post(
            f"/api/runs/{run_id}/payout", json={"clause_id": "lp-1", "exit_value": "0"}
        ).status_code
        == 409
    )


def test_payout_refuses_incomplete_extraction_trace(tmp_path):
    client = payout_client(tmp_path)
    run_id, clause_id, _ = upload_with_deal(client)
    trace_path = tmp_path / "data" / "runs" / run_id / "trace.jsonl"
    trace_path.write_text(trace_path.read_text().replace('"clauses": 1', '"clauses": 2'))
    trace_path.write_text(trace_path.read_text().replace('"clauses":1', '"clauses":2'))

    context = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id})

    assert context.status_code == 200
    assert context.json()["status"] == "needs_review"
    assert "no complete extraction" in context.json()["reason"]


def test_payout_refuses_modified_document_or_missing_digest(tmp_path):
    client = payout_client(tmp_path)
    run_id, clause_id, _ = upload_with_deal(client)
    trace_path = tmp_path / "data" / "runs" / run_id / "trace.jsonl"
    lines = [json.loads(line) for line in trace_path.read_text().splitlines()]
    lines[1]["text_sha256"] = "0" * 64
    trace_path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")

    changed = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id})
    assert changed.status_code == 409
    assert "changed since this run started" in changed.json()["detail"]

    lines[1]["text_sha256"] = None
    trace_path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    missing_hash = client.post(
        f"/api/runs/{run_id}/payout", json={"clause_id": clause_id, "exit_value": "0"}
    )
    assert missing_hash.status_code == 409
    assert "does not record which document text it read" in missing_hash.json()["detail"]


def test_payout_honors_confirm_value_on_clause(tmp_path):
    from tarot.retention import append_trace
    from tarot.schemas import TraceRecord

    client = payout_client(tmp_path, clause_replies={"one times": ONE_X_REPLY})
    run_id, clause_id, state = upload_with_deal(client, f"{ONE_X}\n\n{SPEC_DEAL}")
    bad_clause_reply = {
        "series": "Series A",
        "multiple": {"value": 1, "quote": "one times"},
        "participating": {"value": True, "quote": "not there"},
    }
    (tmp_path / "c2").mkdir()
    client2 = payout_client(tmp_path / "c2", clause_replies={"one times": bad_clause_reply})
    run_id2, clause_id2, state2 = upload_with_deal(client2, f"{ONE_X}\n\n{SPEC_DEAL}")
    trace_path = tmp_path / "c2" / "data" / "runs" / run_id2 / "trace.jsonl"
    last = json.loads(trace_path.read_text().splitlines()[-1])
    store = Store(tmp_path / "c2" / "data" / "tarot.db")
    append_trace(
        store,
        TraceRecord(
            run_id=run_id2,
            document_id=state2["result"]["document_id"],
            clause_id=clause_id2,
            step="confirm_value",
            status="ok",
            input={"attribute": "participating", "value": False},
            output={},
            created_at=datetime.now(UTC),
            text_sha256=last["text_sha256"],
        ),
        tmp_path / "c2" / "data" / "runs",
    )

    context2 = client2.get(f"/api/runs/{run_id2}/payout", params={"clause_id": clause_id2}).json()
    payout2 = client2.post(
        f"/api/runs/{run_id2}/payout", json={"clause_id": clause_id2, "exit_value": "10000000"}
    ).json()

    assert context2["status"] == "ok"
    assert payout2["result"]["payouts"] == {
        "Series A": "4000000.000000",
        "common": "6000000.000000",
    }
    assert (
        client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id}).json()["status"]
        == "ok"
    )
    assert state["result"]["status"] == "ok"


def test_payout_for_two_preferred_series_is_skipped(tmp_path):
    series_b = "Section 4.1 Liquidation. Series B Preferred Stock receives one times and no more."
    clause_replies = {
        "Series B Preferred": ONE_X_REPLY | {"series": "Series B"},
        "one and one-half": SPEC_CLAUSE_REPLY,
    }
    client = payout_client(tmp_path, clause_replies=clause_replies)
    run_id, clause_id, _ = upload_with_deal(client, f"{series_b}\n\n{SPEC_CLAUSE}\n\n{SPEC_DEAL}")

    context = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id}).json()

    assert context["status"] == "needs_review"
    assert "other preferred stock" in context["reason"]


def hold_model_calls(monkeypatch, marker):
    """Returns (held, release, calls). Model calls with the marker wait for the release."""
    held, release, calls = threading.Event(), threading.Event(), []
    answer = LlmClient.complete_json

    def wait(self, messages, schema):
        if marker in json.dumps(messages):
            calls.append(marker)
            held.set()
            release.wait(30)
        return answer(self, messages, schema)

    monkeypatch.setattr(LlmClient, "complete_json", wait)
    return held, release, calls


def test_payouts_and_polls_answer_while_an_upload_waits_for_the_model(tmp_path, monkeypatch):
    # one event loop for every request, as on the real server
    with payout_client(tmp_path) as client, ThreadPoolExecutor() as pool:
        run_id, clause_id, _ = upload_with_deal(client)
        held, release, _ = hold_model_calls(monkeypatch, "Second upload")
        second = upload(client, f"{SPEC_CLAUSE} Second upload.").json()["run_id"]
        try:
            assert held.wait(10)
            url = f"/api/runs/{run_id}/payout"
            body = {"clause_id": clause_id, "exit_value": "10000000"}
            post = pool.submit(client.post, url, json=body)
            context = pool.submit(client.get, url, params={"clause_id": clause_id})
            poll = pool.submit(client.get, f"/api/runs/{second}")

            assert post.result(5).json()["result"]["payouts"]["common"] == "3200000.000000"
            assert context.result(5).json()["status"] == "ok"
            assert poll.result(5).json()["state"] == "running"
        finally:
            release.set()
        assert finished(client, second)["state"] == "done"


def test_a_second_deal_request_during_extraction_does_not_start_another(tmp_path, monkeypatch):
    client = payout_client(tmp_path)
    run_id, _, _ = upload_with_deal(client, extract_deal=False)
    assert client.get(f"/api/runs/{run_id}/deal").status_code == 404
    held, release, calls = hold_model_calls(monkeypatch, "numbers of the deal")
    running = {"run_id": run_id, "state": "running", "error": None}
    with ThreadPoolExecutor() as pool:
        try:
            first = pool.submit(client.post, f"/api/runs/{run_id}/deal").result(5)
            assert held.wait(10)
            second = pool.submit(client.post, f"/api/runs/{run_id}/deal").result(5)
            assert (first.status_code, first.json()) == (202, running)
            assert (second.status_code, second.json()) == (202, running)
            assert client.get(f"/api/runs/{run_id}/deal").json() == running
        finally:
            release.set()
    assert finished_deal(client, run_id)["state"] == "done"
    steps = [step["step"] for step in client.get(f"/api/runs/{run_id}").json()["steps"]]
    assert (len(calls), steps.count("extract_deal_terms")) == (1, 1)


def test_a_failed_deal_extraction_is_reported_and_can_be_started_again(tmp_path, monkeypatch):
    client = payout_client(tmp_path)
    run_id, _, _ = upload_with_deal(client, extract_deal=False)

    def down(self, messages, schema):
        raise LlmError("http://internal:8000 did not answer")

    with monkeypatch.context() as patch:
        patch.setattr(LlmClient, "complete_json", down)
        assert client.post(f"/api/runs/{run_id}/deal").status_code == 202
        failed = finished_deal(client, run_id)

    assert failed["state"] == "failed"
    assert failed["error"] == "the language model is unavailable: nothing was extracted"
    assert client.post(f"/api/runs/{run_id}/deal").status_code == 202
    assert finished_deal(client, run_id)["state"] == "done"


def deal_of(invested, pre_money, post_money):
    """The text and the model reply of a deal. A None amount is left out."""
    labels = {
        "invested": ("Investment Amount", invested),
        "pre_money": ("Pre-Money Valuation", pre_money),
        "post_money": ("Post-Money Valuation", post_money),
    }
    lines = {name: f"{label}: {text}" for name, (label, text) in labels.items() if text}
    reply = {k: v for k, v in SPEC_DEAL_REPLY.items() if k not in labels}
    for name, line in lines.items():
        reply[name] = [{"value": re.sub(r"\D", "", line), "quote": line}]
    text = "Company: Acme, Inc.\nRound: Series A\n" + "\n".join(lines.values()) + "\n"
    return text, reply


@pytest.mark.parametrize(
    ("invested", "post_money", "point"),
    [
        ("$5,000,000", "$30,000,000", "30000000"),
        ("$1,000,000", "$6,000,000", "6000000"),
        ("$2,000,000", "$6,000,000", "6000000"),
    ],
)
def test_the_conversion_point_is_exact_for_a_repeating_ownership(
    tmp_path, invested, post_money, point
):
    text, reply = deal_of(invested, None, post_money)
    client = payout_client(tmp_path, clause_replies={"one times": ONE_X_REPLY}, deal_reply=reply)
    run_id, clause_id, _ = upload_with_deal(client, f"{ONE_X}\n\n{text}")

    context = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id}).json()
    result = client.post(
        f"/api/runs/{run_id}/payout", json={"clause_id": clause_id, "exit_value": point}
    ).json()["result"]

    assert context["conversion_point"] == point
    assert context["benchmark_conversion_point"] == point
    for key in ("payouts", "benchmark_payouts"):
        assert sum(Decimal(v) for v in result[key].values()) == Decimal(point)


@pytest.mark.parametrize(
    ("amounts", "status", "reason", "conflicts"),
    [
        (
            ("$4,000,000", "$16,000,000", "$30,000,000"),
            "conflict_detected",
            "pre-money plus invested is not the stated post-money",
            [
                ("invested", "4000000", "USD"),
                ("pre_money", "16000000", "USD"),
                ("post_money", "30000000", "USD"),
            ],
        ),
        (
            ("$4,000,000", "EUR 16,000,000", None),
            "needs_review",
            "the invested amount and the valuation are in different currencies",
            [("invested", "4000000", "USD"), ("pre_money", "16000000", "EUR")],
        ),
        (
            ("$40,000,000", None, "$30,000,000"),
            "needs_review",
            "the invested amount is larger than the post-money valuation",
            [("invested", "40000000", "USD"), ("post_money", "30000000", "USD")],
        ),
    ],
)
def test_contradictory_deal_numbers_are_not_reported_as_missing(
    tmp_path, amounts, status, reason, conflicts
):
    text, reply = deal_of(*amounts)
    client = payout_client(tmp_path, deal_reply=reply)
    run_id, clause_id, _ = upload_with_deal(client, f"{SPEC_CLAUSE}\n\n{text}")

    context = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id}).json()
    payout = client.post(
        f"/api/runs/{run_id}/payout", json={"clause_id": clause_id, "exit_value": "0"}
    ).json()

    assert (context["status"], context["reason"], context["missing"]) == (status, reason, [])
    found = [
        (c["name"], c["stated"]["value"], c["stated"]["currency"]) for c in context["conflicts"]
    ]
    assert found == conflicts
    assert all(c["stated"]["evidence"]["quote"] in text for c in context["conflicts"])
    assert (payout["status"], payout["reason"], payout["result"]) == (status, reason, None)


def test_two_values_for_the_invested_amount_are_a_conflict(tmp_path):
    text, reply = deal_of("$4,000,000", "$16,000,000", None)
    other = "Aggregate Investment: $5,000,000"
    reply["invested"].append({"value": "5000000", "quote": other})
    client = payout_client(tmp_path, deal_reply=reply)
    run_id, clause_id, _ = upload_with_deal(client, f"{SPEC_CLAUSE}\n\n{text}{other}\n")

    context = client.get(f"/api/runs/{run_id}/payout", params={"clause_id": clause_id}).json()

    assert context["status"] == "conflict_detected"
    assert "invested" not in context["missing"]
    found = [(c["name"], c["stated"]["value"]) for c in context["conflicts"]]
    assert found == [("invested", "4000000"), ("invested", "5000000")]


@pytest.mark.parametrize("raw", [b"\xff", b'{"clause_id": "my secret"', b'{"my": "secret"}'])
def test_an_unreadable_payout_body_is_refused_without_an_echo(tmp_path, raw):
    client = payout_client(tmp_path)
    run_id, _, _ = upload_with_deal(client, extract_deal=False)

    response = client.post(f"/api/runs/{run_id}/payout", content=raw)

    assert response.status_code == 422
    assert all("input" not in error for error in response.json()["detail"])
    assert "secret" not in response.text


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_a_database_that_is_down_is_named_by_the_payout(tmp_path, monkeypatch, method):
    client = payout_client(tmp_path)
    run_id, clause_id, _ = upload_with_deal(client)

    def locked(self, document_id):
        raise sqlite3.OperationalError("database is locked at /private/tarot.db")

    monkeypatch.setattr(Store, "get", locked)
    url = f"/api/runs/{run_id}/payout"
    if method == "GET":
        response = client.get(url, params={"clause_id": clause_id})
    else:
        response = client.post(url, json={"clause_id": clause_id, "exit_value": "0"})

    assert (response.status_code, response.json()) == (
        502,
        {"detail": "The database is unavailable"},
    )
    declared = client.get("/openapi.json").json()["paths"]["/api/runs/{run_id}/payout"]
    assert "502" in declared[method.lower()]["responses"]


_PNG = b"\x89PNG\r\n\x1a\nfake-png-bytes"


def _add_ocr_doubt(tmp_path, deps, run_id, document_id, *, with_image):
    store = Store(tmp_path / "data" / "tarot.db")
    parsed = store.get(document_id)
    text_hash = sha256_hex(parsed.text)
    image_name = f"{parsed.document.content_hash}-page-1.png"
    if with_image:
        pages_dir = deps.upload_dir / PAGE_IMAGE_FOLDER
        pages_dir.mkdir(parents=True, exist_ok=True)
        (pages_dir / image_name).write_bytes(_PNG)
    page = Page(
        number=1,
        engine=PageEngine.paddleocr_vl,
        span=Span(start=0, end=len(parsed.text)),
        image=image_name,
    )
    updated_doc = parsed.document.model_copy(update={"file_type": FileType.PDF, "pages": (page,)})
    store.db.execute(
        "UPDATE documents SET document_json = ?, parser_version = ? WHERE document_id = ?",
        (updated_doc.model_dump_json(), PDF_PARSER_VERSION, document_id),
    )
    store.db.commit()
    records = traces.read(run_id, deps.runs)
    clause_id = next(r.clause_id for r in records if r.step == "extract" and r.clause_id)
    reading = OcrReading(
        attribute="multiple",
        page=1,
        first="1x",
        second="2x",
        comparison=Comparison.differ,
    )
    traces.append(
        TraceRecord(
            run_id=run_id,
            document_id=document_id,
            clause_id=clause_id,
            step="ocr_check",
            status=Status.needs_review,
            input={"content_hash": parsed.document.content_hash},
            output={"readings": [reading.model_dump(mode="json")]},
            created_at=datetime.now(UTC),
            text_sha256=text_hash,
        ),
        deps.runs,
    )
    return clause_id


def test_upload_with_ocr_doubt_includes_page_image_url_and_serves_png(tmp_path):
    held = []
    client = make_client(
        tmp_path, factory=deps_with(tmp_path, held.append, replies={"one times": BAD_QUOTE_REPLY})
    )
    first = read(client, ONE_X)
    (deps,) = held
    document_id = first["result"]["document_id"]
    clause_id = _add_ocr_doubt(tmp_path, deps, first["run_id"], document_id, with_image=True)
    # the doubt was added after the run ended, and only a save reads the trace for doubts again
    assert client.post(f"/api/runs/{first['run_id']}/confirm", json={}).status_code == 200

    state = client.get(f"/api/runs/{first['run_id']}").json()
    (doubt,) = state["result"]["ocr_doubts"]
    assert doubt == {
        "scope": "clause",
        "clause_id": clause_id,
        "attribute": "multiple",
        "page": 1,
        "first": "1x",
        "second": "2x",
        "comparison": "differ",
        "reason": None,
        "candidates": [],
        "image_url": f"/api/runs/{first['run_id']}/pages/1",
    }

    image = client.get(doubt["image_url"])
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.headers["x-content-type-options"] == "nosniff"
    assert image.content == _PNG

    missing_page = client.get(f"/api/runs/{first['run_id']}/pages/99")
    assert missing_page.status_code == 404
    assert "not available" in missing_page.json()["detail"]

    places = Places(Store(tmp_path / "data" / "tarot.db"), deps.qdrant, deps.upload_dir, deps.runs)
    assert delete_document(places, document_id).status == "deleted"
    assert client.get(doubt["image_url"]).status_code == 404


def test_ocr_doubt_without_page_image_sets_image_url_none(tmp_path):
    held = []
    client = make_client(
        tmp_path, factory=deps_with(tmp_path, held.append, replies={"one times": BAD_QUOTE_REPLY})
    )
    first = read(client, ONE_X)
    (deps,) = held
    document_id = first["result"]["document_id"]
    _add_ocr_doubt(tmp_path, deps, first["run_id"], document_id, with_image=False)
    # the doubt was added after the run ended, and only a save reads the trace for doubts again
    assert client.post(f"/api/runs/{first['run_id']}/confirm", json={}).status_code == 200

    state = client.get(f"/api/runs/{first['run_id']}").json()
    (doubt,) = state["result"]["ocr_doubts"]
    assert doubt["image_url"] is None
    response = client.get(f"/api/runs/{first['run_id']}/pages/1")
    assert response.status_code == 404
    assert "not available" in response.json()["detail"]


def test_deal_terms_calls_extract_deal_terms_and_reuses_trace(tmp_path):
    calls = 0

    def count_calls(deps):
        original = deps.llm.complete_json

        def counted(messages, schema):
            nonlocal calls
            calls += 1
            return original(messages, schema)

        deps.llm.complete_json = counted

    client = make_client(tmp_path, factory=deps_with(tmp_path, count_calls))
    state = read(client, ONE_X)
    before = calls

    first = client.post(f"/api/runs/{state['run_id']}/deal-terms")
    assert first.status_code == 200, first.text
    after_first = calls
    assert after_first > before
    review = first.json()
    assert "invested" in review["deal"]["missing"]
    assert review["ocr_doubts"] == []

    second = client.post(f"/api/runs/{state['run_id']}/deal-terms")
    assert second.status_code == 200
    assert second.json() == review
    assert calls == after_first

    assert client.post("/api/runs/unknown/deal-terms").status_code == 404


def test_confirm_resolves_conflict_scores_clause_and_marks_user_origin(tmp_path):
    replies = {"one times": ONE_X_REPLY, "two times": TWO_X_REPLY}
    client = make_client(tmp_path, replies=replies)
    state = read(client, f"{ONE_X}\n\n{TWO_X}")
    (reading,) = state["result"]["readings"]
    assert reading["status"] == "conflict_detected"
    assert reading["sheet"] is None
    clause_id = reading["clause"]["clause_id"]

    confirmed = client.post(
        f"/api/runs/{state['run_id']}/confirm",
        json={
            "clauses": [
                {"clause_id": clause_id, "attribute": "multiple", "value": 2},
                {"clause_id": clause_id, "attribute": "participating", "value": False},
            ]
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    payload = confirmed.json()
    (updated,) = payload["result"]["readings"]
    assert updated["status"] == "ok"
    assert updated["sheet"]["rule_result"]["score"] == 50
    assert updated["clause"]["user_confirmed"] == ["multiple", "participating"]
    assert updated["clause"].get("user_supplied", []) == []
    paragraph = " ".join(claim["text"] for claim in updated["paragraph"]["claims"])
    assert "confirmed by you" in paragraph

    polled = client.get(f"/api/runs/{state['run_id']}").json()
    assert polled["result"]["readings"][0]["sheet"]["rule_result"]["score"] == 50

    # Typing a value not in the document marks it as user_supplied.
    supplied = client.post(
        f"/api/runs/{state['run_id']}/confirm",
        json={"clauses": [{"clause_id": clause_id, "attribute": "multiple", "value": 1.5}]},
    )
    assert supplied.status_code == 200, supplied.text
    (updated_supplied,) = supplied.json()["result"]["readings"]
    assert updated_supplied["clause"]["user_supplied"] == ["multiple"]
    assert updated_supplied["clause"]["user_confirmed"] == ["participating"]
    supplied_text = " ".join(claim["text"] for claim in updated_supplied["paragraph"]["claims"])
    assert "supplied by you" in supplied_text

    steps = [r.step for r in traces.read(state["run_id"], tmp_path / "data" / "runs")]
    assert steps.count("confirm_value") == 3


def test_confirm_supplies_deal_term_and_recomputes_ownership(tmp_path):
    def empty_deal(deps):
        original = deps.llm.complete_json

        def reply(messages, schema):
            if "Extract the numbers of the deal" in messages[0]["content"]:
                return "{}"
            return original(messages, schema)

        deps.llm.complete_json = reply

    client = make_client(tmp_path, factory=deps_with(tmp_path, empty_deal))
    state = read(client, ONE_X)
    assert client.post(f"/api/runs/{state['run_id']}/deal-terms").status_code == 200

    saved = client.post(
        f"/api/runs/{state['run_id']}/confirm",
        json={
            "deal_terms": [
                {"name": "invested", "value": "2000000", "currency": "USD"},
                {"name": "pre_money", "value": "8000000", "currency": "USD"},
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    deal = saved.json()["deal"]
    assert deal["ownership"] == "0.2"
    assert deal["terms"]["invested"]["user_supplied"] is True
    assert deal["terms"]["pre_money"]["user_supplied"] is True
    steps = [r.step for r in traces.read(state["run_id"], tmp_path / "data" / "runs")]
    assert steps.count("supply_deal_term") == 2


@pytest.mark.parametrize(
    ("bad_clauses", "bad_deal", "expected_key"),
    [
        ([("multiple", "abc")], [], "clause:{cid}:multiple"),
        ([("multiple", -2)], [], "clause:{cid}:multiple"),
        ([], [("invested", "not-a-number")], "deal:invested"),
        ([], [("invested", "-500")], "deal:invested"),
    ],
)
def test_confirm_refuses_invalid_values_atomically_and_saves_nothing(
    tmp_path, bad_clauses, bad_deal, expected_key
):
    replies = {"one times": ONE_X_REPLY, "two times": TWO_X_REPLY}
    client = make_client(tmp_path, replies=replies)
    state = read(client, f"{ONE_X}\n\n{TWO_X}")
    clause_id = state["result"]["readings"][0]["clause"]["clause_id"]
    assert client.post(f"/api/runs/{state['run_id']}/deal-terms").status_code == 200

    clauses = [{"clause_id": clause_id, "attribute": "participating", "value": False}]
    clauses.extend(
        {"clause_id": clause_id, "attribute": name, "value": value} for name, value in bad_clauses
    )
    deal_terms = [{"name": name, "value": value, "currency": "USD"} for name, value in bad_deal]
    response = client.post(
        f"/api/runs/{state['run_id']}/confirm",
        json={"clauses": clauses, "deal_terms": deal_terms},
    )

    assert response.status_code == 422, response.text
    field_errors = response.json()["field_errors"]
    assert expected_key.format(cid=clause_id) in field_errors
    steps = [r.step for r in traces.read(state["run_id"], tmp_path / "data" / "runs")]
    assert "confirm_value" not in steps
    assert "supply_deal_term" not in steps
    polled = client.get(f"/api/runs/{state['run_id']}").json()
    assert polled["result"]["readings"][0]["status"] == "conflict_detected"


def test_confirm_skipping_everything_saves_nothing_and_keeps_gaps(tmp_path):
    replies = {"one times": ONE_X_REPLY, "two times": TWO_X_REPLY}
    client = make_client(tmp_path, replies=replies)
    state = read(client, f"{ONE_X}\n\n{TWO_X}")
    assert client.post(f"/api/runs/{state['run_id']}/deal-terms").status_code == 200

    response = client.post(f"/api/runs/{state['run_id']}/confirm", json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["result"]["readings"][0]["status"] == "conflict_detected"
    assert "invested" in body["deal"]["missing"]
    steps = [r.step for r in traces.read(state["run_id"], tmp_path / "data" / "runs")]
    assert "confirm_value" not in steps
    assert "supply_deal_term" not in steps


def test_confirm_unknown_or_deleted_run_returns_404(tmp_path):
    held = []
    client = make_client(tmp_path, factory=deps_with(tmp_path, held.append))
    assert client.post("/api/runs/unknown/confirm", json={}).status_code == 404

    state = read(client, ONE_X)
    (deps,) = held
    places = Places(Store(tmp_path / "data" / "tarot.db"), deps.qdrant, deps.upload_dir, deps.runs)
    assert delete_document(places, state["result"]["document_id"]).status == "deleted"
    assert client.post(f"/api/runs/{state['run_id']}/confirm", json={}).status_code == 404


def test_deal_terms_llm_outage_returns_503_without_paths(tmp_path):
    def down_on_deal(deps):
        original = deps.llm.complete_json

        def fail_on_deal(messages, schema):
            if "Extract the numbers of the deal" in messages[0]["content"]:
                raise LlmError("http://internal:9999 refused")
            return original(messages, schema)

        deps.llm.complete_json = fail_on_deal

    client = make_client(tmp_path, factory=deps_with(tmp_path, down_on_deal))
    state = read(client, ONE_X)
    response = client.post(f"/api/runs/{state['run_id']}/deal-terms")
    assert response.status_code == 503
    assert "internal" not in response.json()["detail"]


def test_resolved_deal_ocr_doubt_is_cleared_on_confirm(tmp_path):
    def empty_deal(deps):
        original = deps.llm.complete_json

        def reply(messages, schema):
            if "Extract the numbers of the deal" in messages[0]["content"]:
                return "{}"
            return original(messages, schema)

        deps.llm.complete_json = reply

    held = []
    client = make_client(
        tmp_path, factory=deps_with(tmp_path, lambda d: (empty_deal(d), held.append(d)))
    )
    state = read(client, ONE_X)
    (deps,) = held
    document_id = state["result"]["document_id"]
    run_id = state["run_id"]
    store = Store(tmp_path / "data" / "tarot.db")
    parsed = store.get(document_id)
    doubt = OcrReading(
        attribute="invested",
        page=1,
        first="2000000",
        second="3000000",
        comparison=Comparison.differ,
    )
    traces.append(
        TraceRecord(
            run_id=run_id,
            document_id=document_id,
            clause_id=None,
            step="extract_deal_terms",
            status=Status.missing_evidence,
            input={
                "document_id": document_id,
                "run_id": run_id,
                "ocr_readings": [doubt.model_dump(mode="json")],
            },
            output={
                "document_id": document_id,
                "run_id": run_id,
                "deal": {
                    "document_id": document_id,
                    "status": "missing_evidence",
                    "terms": {
                        name: {"status": "missing_evidence"}
                        for name in (
                            "company_name",
                            "round",
                            "series",
                            "invested",
                            "pre_money",
                            "post_money",
                            "share_price",
                            "shares_purchased",
                            "fully_diluted_shares",
                        )
                    },
                    "missing": ["invested"],
                    "ownership_reason": "the invested amount is not stated",
                },
            },
            created_at=datetime.now(UTC),
            text_sha256=sha256_hex(parsed.text),
        ),
        deps.runs,
    )

    before = client.post(f"/api/runs/{run_id}/deal-terms")
    assert before.status_code == 200, before.text
    assert [d["attribute"] for d in before.json()["ocr_doubts"]] == ["invested"]

    saved = client.post(
        f"/api/runs/{run_id}/confirm",
        json={"deal_terms": [{"name": "invested", "value": "2000000", "currency": "USD"}]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["deal_doubts"] == []

    after = client.post(f"/api/runs/{run_id}/deal-terms")
    assert after.status_code == 200
    assert after.json()["ocr_doubts"] == []


def test_page_image_rejects_traversal_and_symlink_escape(tmp_path):
    held = []
    client = make_client(
        tmp_path, factory=deps_with(tmp_path, held.append, replies={"one times": BAD_QUOTE_REPLY})
    )
    first = read(client, ONE_X)
    (deps,) = held
    document_id = first["result"]["document_id"]
    run_id = first["run_id"]
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"SECRET")
    store = Store(tmp_path / "data" / "tarot.db")
    parsed = store.get(document_id)
    image_name = f"{parsed.document.content_hash}-page-1.png"
    pages_dir = deps.upload_dir / PAGE_IMAGE_FOLDER
    pages_dir.mkdir(parents=True, exist_ok=True)
    (pages_dir / image_name).symlink_to(secret)
    page = Page(
        number=1,
        engine=PageEngine.paddleocr_vl,
        span=Span(start=0, end=len(parsed.text)),
        image=image_name,
    )
    updated_doc = parsed.document.model_copy(update={"file_type": FileType.PDF, "pages": (page,)})
    store.db.execute(
        "UPDATE documents SET document_json = ?, parser_version = ? WHERE document_id = ?",
        (updated_doc.model_dump_json(), PDF_PARSER_VERSION, document_id),
    )
    store.db.commit()

    symlink_resp = client.get(f"/api/runs/{run_id}/pages/1")
    assert symlink_resp.status_code == 404
    assert b"SECRET" not in symlink_resp.content

    tampered = json.loads(updated_doc.model_dump_json())
    tampered["pages"][0]["image"] = "../../secret.png"
    store.db.execute(
        "UPDATE documents SET document_json = ? WHERE document_id = ?",
        (json.dumps(tampered), document_id),
    )
    store.db.commit()
    traversal_resp = client.get(f"/api/runs/{run_id}/pages/1")
    assert traversal_resp.status_code == 404
    assert b"SECRET" not in traversal_resp.content


UNNAMED_2X = "Section 4.2 Liquidation Preference. Holders receive two times their price."
UNNAMED_2X_REPLY = {"multiple": {"value": 2, "quote": "two times"}}
UNNAMED_NOTE = "Check by hand: the filing also states terms without naming a series"


def confirm(client, state, *choices, deal_terms=()):
    clauses = [{"clause_id": c, "attribute": name, "value": value} for c, name, value in choices]
    return client.post(
        f"/api/runs/{state['run_id']}/confirm",
        json={"clauses": clauses, "deal_terms": list(deal_terms)},
    )


def read_named_and_unnamed(tmp_path):
    client = make_client(
        tmp_path, replies={"one times": ONE_X_REPLY, "two times": UNNAMED_2X_REPLY}
    )
    state = read(client, f"{ONE_X}\n\n{UNNAMED_2X}")
    named, unnamed = state["result"]["readings"]
    assert (named["clause"]["series"], unnamed["clause"]["series"]) == ("Series A", None)
    assert UNNAMED_NOTE in named["notes"]
    assert UNNAMED_NOTE in unnamed["notes"]
    return client, state, named["clause"]["clause_id"], unnamed["clause"]["clause_id"]


@pytest.mark.parametrize("path", ["confirm", "deal-terms", "pages/1"])
def test_a_half_written_trace_line_is_a_retryable_error_and_keeps_the_run(tmp_path, path):
    client = make_client(tmp_path)
    state = read(client, ONE_X)
    url = f"/api/runs/{state['run_id']}"

    def ask():
        if path == "pages/1":
            return client.get(f"{url}/{path}")
        return client.post(f"{url}/{path}", json={} if path == "confirm" else None)

    trace = tmp_path / "data" / "runs" / state["run_id"] / "trace.jsonl"
    written = trace.read_bytes()
    trace.write_bytes(written + b'{"run_id":')

    response = ask()
    assert response.status_code == 503, response.text
    assert "again" in response.json()["detail"]

    trace.write_bytes(written)
    assert client.get(url).json() == state
    assert ask().status_code == (404 if path == "pages/1" else 200)


def fail_the_second_write(monkeypatch):
    written = []

    def append(store, record, runs):
        if record.step in ("confirm_value", "supply_deal_term"):
            written.append(record.step)
            if len(written) == 2:
                raise OSError("no space left at /private/runs")
        append_trace(store, record, runs)

    monkeypatch.setattr("tarot.mcp_server.server.append_trace", append)


def test_a_failure_on_the_second_write_shows_and_names_what_was_saved(tmp_path, monkeypatch):
    client = make_client(tmp_path, replies={"one times": ONE_X_REPLY, "two times": TWO_X_REPLY})
    state = read(client, f"{ONE_X}\n\n{TWO_X}")
    clause_id = state["result"]["readings"][0]["clause"]["clause_id"]
    fail_the_second_write(monkeypatch)
    multiple, participating = (clause_id, "multiple", 2), (clause_id, "participating", False)

    failed = confirm(client, state, multiple, participating)

    assert failed.status_code == 409
    detail = failed.json()["detail"]
    assert "Saved: multiple (liquidation preference, Series A)." in detail
    assert "Not saved: participating (liquidation preference, Series A)." in detail
    assert "/private" not in detail
    (shown,) = client.get(f"/api/runs/{state['run_id']}").json()["result"]["readings"]
    assert shown["clause"]["attributes"]["multiple"] == 2
    assert shown["clause"]["user_confirmed"] == ["multiple"]
    assert shown["status"] == "conflict_detected"

    (saved,) = confirm(client, state, participating).json()["result"]["readings"]
    assert saved["sheet"]["rule_result"]["score"] == 50


def test_a_deal_write_that_fails_after_a_clause_write_keeps_the_clause(tmp_path, monkeypatch):
    client = make_client(tmp_path, replies={"one times": ONE_X_REPLY, "two times": TWO_X_REPLY})
    state = read(client, f"{ONE_X}\n\n{TWO_X}")
    clause_id = state["result"]["readings"][0]["clause"]["clause_id"]
    assert client.post(f"/api/runs/{state['run_id']}/deal-terms").status_code == 200
    fail_the_second_write(monkeypatch)
    invested = {"name": "invested", "value": "2000000", "currency": "USD"}

    failed = confirm(client, state, (clause_id, "multiple", 2), deal_terms=[invested])

    assert failed.status_code == 409
    assert "Not saved: invested." in failed.json()["detail"]
    (shown,) = client.get(f"/api/runs/{state['run_id']}").json()["result"]["readings"]
    assert shown["clause"]["user_confirmed"] == ["multiple"]
    deal = client.post(f"/api/runs/{state['run_id']}/deal-terms").json()["deal"]
    assert "invested" in deal["missing"]


def test_a_finished_run_with_an_ocr_doubt_does_not_wait_for_another_upload(tmp_path):
    release, started, held = threading.Event(), threading.Event(), []
    started.set()

    def slow(deps):
        held.append(deps)
        answer = deps.llm.complete_json

        def wait(messages, schema):
            started.set()
            release.wait(10)
            return answer(messages, schema)

        deps.llm.complete_json = wait

    release.set()
    client = make_client(
        tmp_path, factory=deps_with(tmp_path, slow, replies={"one times": BAD_QUOTE_REPLY})
    )
    first = read(client, ONE_X)
    run_id, document_id = first["run_id"], first["result"]["document_id"]
    _add_ocr_doubt(tmp_path, held[0], run_id, document_id, with_image=True)
    (stored_doubt,) = confirm(client, first).json()["result"]["ocr_doubts"]
    release.clear()
    started.clear()
    second = upload(client, TWO_X).json()["run_id"]
    try:
        assert started.wait(5)
        with ThreadPoolExecutor(1) as pool:
            asked = pool.submit(client.get, f"/api/runs/{run_id}")
            try:
                state = asked.result(timeout=2).json()
            finally:
                release.set()
    finally:
        release.set()
    assert state["result"]["ocr_doubts"] == [stored_doubt]
    assert finished(client, second)["state"] == "done"


def test_notes_that_still_apply_are_kept_and_two_equal_values_do_not_warn(tmp_path):
    client, state, named, unnamed = read_named_and_unnamed(tmp_path)

    saved = confirm(client, state, (named, "multiple", 1), (unnamed, "multiple", 1))

    assert saved.status_code == 200, saved.text
    assert saved.json()["warnings"] == []
    for reading in saved.json()["result"]["readings"]:
        assert UNNAMED_NOTE in reading["notes"]
        assert not any("contradicts" in note for note in reading["notes"])


def test_a_later_save_refreshes_the_notes_of_the_other_clauses(tmp_path):
    client, state, named, unnamed = read_named_and_unnamed(tmp_path)
    warning = f"multiple contradicts clause '{unnamed}'"

    first = confirm(client, state, (named, "multiple", 1)).json()
    assert first["warnings"] == [warning]
    assert warning in first["result"]["readings"][0]["notes"]

    second = confirm(client, state, (unnamed, "multiple", 1)).json()
    assert second["warnings"] == []
    assert warning not in second["result"]["readings"][0]["notes"]
    assert second["result"]["readings"][0]["sheet"]["rule_result"]["score"] == 20

    third = confirm(client, state, (unnamed, "series", "Series B")).json()
    assert all(UNNAMED_NOTE not in r["notes"] for r in third["result"]["readings"])


def test_an_ocr_note_stays_until_the_user_settles_its_attribute(tmp_path, monkeypatch):
    note = "Check by hand: original_issue_price read from a scanned page by one OCR reader only"
    monkeypatch.setattr("tarot.slice.run.review_ocr_numbers", lambda clause, _: (clause, (note,)))
    client = make_client(tmp_path, replies={"one times": ONE_X_REPLY, "two times": TWO_X_REPLY})
    state = read(client, f"{ONE_X}\n\n{TWO_X}")
    clause_id = state["result"]["readings"][0]["clause"]["clause_id"]

    both = (clause_id, "multiple", 2), (clause_id, "participating", False)
    (scored,) = confirm(client, state, *both).json()["result"]["readings"]
    assert scored["status"] == "ok"
    assert note in scored["notes"]

    (settled,) = confirm(client, state, (clause_id, "original_issue_price", 3)).json()["result"][
        "readings"
    ]
    assert note not in settled["notes"]


def test_a_doubtful_cap_can_be_settled_as_not_stated_and_the_clause_is_scored(tmp_path):
    cap = {"participation_cap_multiple": {"value": 3, "quote": "three times"}}
    client = make_client(tmp_path, replies={"one times": ONE_X_REPLY | cap})
    state = read(client, ONE_X)
    (reading,) = state["result"]["readings"]
    assert reading["clause"]["attributes"]["participating"] is False
    assert reading["clause"]["to_review"] == ["participation_cap_multiple"]
    assert reading["sheet"] is None

    clause_id = reading["clause"]["clause_id"]
    saved = confirm(client, state, (clause_id, "participation_cap_multiple", None))

    (settled,) = saved.json()["result"]["readings"]
    assert settled["clause"]["user_left_out"] == ["participation_cap_multiple"]
    assert (settled["status"], settled["sheet"]["rule_result"]["score"]) == ("ok", 20)


def test_deal_numbers_saved_in_the_confirm_form_reach_the_payout(tmp_path):
    client = payout_client(tmp_path, deal_reply={})
    state = read(client, SPEC_CLAUSE)
    run_url = f"/api/runs/{state['run_id']}"
    clause_id = state["result"]["readings"][0]["clause"]["clause_id"]
    assert client.post(f"{run_url}/deal-terms").status_code == 200
    before = client.get(f"{run_url}/payout", params={"clause_id": clause_id}).json()
    assert (before["status"], before["has_deal_terms"]) == ("missing_evidence", True)

    saved = confirm(
        client,
        state,
        deal_terms=[
            {"name": "invested", "value": "4000000", "currency": "USD"},
            {"name": "pre_money", "value": "16000000", "currency": "USD"},
        ],
    )
    assert saved.status_code == 200, saved.text

    after = client.get(f"{run_url}/payout", params={"clause_id": clause_id}).json()
    assert (after["status"], after["invested"], after["ownership"]) == ("ok", "4000000", "0.2")
    paid = client.post(
        f"{run_url}/payout", json={"clause_id": clause_id, "exit_value": "10000000"}
    ).json()
    assert paid["result"]["payouts"] == {"Series A": "6800000.000000", "common": "3200000.000000"}
