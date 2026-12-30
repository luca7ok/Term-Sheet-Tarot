import re
import runpy
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_slice import (
    BAD_QUOTE_REPLY,
    ONE_X,
    ONE_X_REPLY,
    TWO_X,
    TWO_X_REPLY,
    FilingWithFakeModel,
)

from tarot.api.app import create_app
from tarot.llm import LlmClient
from tarot.policy import PolicyResult, PolicyServiceError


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
    client = make_client(tmp_path, max_bytes=10)
    head = b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\n'
    sent = 0

    def body():
        nonlocal sent
        yield head
        for _ in range(1000):
            sent += 1
            yield b"x" * 1024
        yield b"\r\n--b--\r\n"

    headers = {"content-type": "multipart/form-data; boundary=b"}
    response = client.post("/api/uploads", content=body(), headers=headers)

    assert response.status_code == 413
    assert "larger than" in response.json()["detail"]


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
    # the upload was recorded before the screen, so retention owns the file
    assert len(stored(tmp_path)) == 1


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

    assert bound == {"host": "127.0.0.1", "port": 8000}
