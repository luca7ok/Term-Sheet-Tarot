import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml

from tarot import llm, policy
from tarot.ingest import ocr
from tarot.mcp_server import server

ROOT = Path(__file__).parent.parent
CARD_GIB = 31.8
OCR_GIB = 8
FREE_GIB = 3


@pytest.fixture(scope="module")
def services():
    return yaml.safe_load((ROOT / "serving/docker-compose.yml").read_text())["services"]


def options(service):
    words = shlex.split(service["command"])
    return words[0], dict(zip(words, words[1:], strict=False))


def fraction(service):
    return float(options(service)[1]["--gpu-memory-utilization"])


def test_memory_leaves_room_for_ocr_and_3_gb(services):
    total = fraction(services["llm"]) + fraction(services["policy"])
    assert total < 0.9
    assert total * CARD_GIB + OCR_GIB + FREE_GIB <= CARD_GIB


def test_only_ocr_waits_to_be_asked_for(services):
    assert {name: s.get("profiles") for name, s in services.items()} == {
        "llm": None,
        "policy": None,
        "ocr": ["ocr"],
    }


def test_every_port_is_bound_to_localhost(services):
    for service in services.values():
        assert service["ports"]
        assert all(re.fullmatch(r"127\.0\.0\.1:\d+:\d+", port) for port in service["ports"])
        assert "network_mode" not in service


def test_every_image_has_a_version_and_a_digest(services):
    for service in services.values():
        name, digest = service["image"].split("@")
        tag = name.rsplit(":", 1)[1]
        assert "latest" not in tag and re.search(r"\d+\.\d+", tag)
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest)


def test_every_vllm_model_has_a_pinned_revision(services):
    for name in ("llm", "policy"):
        assert re.fullmatch(r"[0-9a-f]{40}", options(services[name])[1]["--revision"])


def test_models_and_ports_match_what_the_app_asks_for(services):
    assert options(services["llm"])[0] == llm.DEFAULT_MODEL
    assert options(services["policy"])[0] == policy.MODEL
    urls = {"llm": llm.DEFAULT_URL, "policy": policy.DEFAULT_URL, "ocr": ocr.DEFAULT_URL}
    ports = {
        "llm": ["127.0.0.1:8000:8000"],
        "policy": ["127.0.0.1:8001:8000"],
        "ocr": ["127.0.0.1:8080:8080"],
    }
    assert {name: service["ports"] for name, service in services.items()} == ports
    for name, url in urls.items():
        _, host_port, container_port = ports[name][0].split(":")
        assert urlsplit(url).port == int(host_port)
        assert options(services[name])[1].get("--port", "8000") == container_port


def test_example_settings_match_the_defaults_of_the_app():
    lines = (ROOT / ".env.example").read_text().splitlines()
    settings = {name: value.strip('"') for name, value in (line.split("=", 1) for line in lines)}
    assert settings["TAROT_LLM_URL"] == llm.DEFAULT_URL
    assert settings["TAROT_LLM_MODEL"] == llm.DEFAULT_MODEL
    assert settings["TAROT_POLICY_URL"] == policy.DEFAULT_URL
    assert settings["TAROT_OCR_URL"] == ocr.DEFAULT_URL
    assert settings["TAROT_EMBED_ALLOW_CPU"] == "0"


def test_the_language_model_starts_without_adapters(services):
    command = services["llm"]["command"]
    assert command.count("--enable-lora") == 2
    for letter in "AB":
        assert f"${{TAROT_LORA_{letter}:+--enable-lora}}" in command
    assert (
        '--lora-modules "${TAROT_LORA_A:+lora-a=/adapters/a}" "${TAROT_LORA_B:+lora-b=/adapters/b}"'
    ) in command
    assert [v for v in services["llm"]["volumes"] if "/adapters" in v] == [
        "${TAROT_LORA_A:-/dev/null}:/adapters/a:ro",
        "${TAROT_LORA_B:-/dev/null}:/adapters/b:ro",
    ]


def test_the_language_model_answers_without_writing_out_its_thinking(services):
    kwargs = json.loads(options(services["llm"])[1]["--default-chat-template-kwargs"])
    assert kwargs["enable_thinking"] is False


@pytest.mark.parametrize(("setting", "allowed"), [(None, False), ("0", False), ("1", True)])
def test_a_setting_lets_embeddings_run_on_the_cpu(monkeypatch, tmp_path, setting, allowed):
    seen = []
    monkeypatch.setattr(server, "qwen_embedder", lambda allow_cpu: seen.append(allow_cpu))
    monkeypatch.setattr(server, "qwen_token_counter", lambda: None)
    monkeypatch.setenv("TAROT_DB", str(tmp_path / "t.db"))
    monkeypatch.delenv("TAROT_EMBED_ALLOW_CPU", raising=False)
    if setting is not None:
        monkeypatch.setenv("TAROT_EMBED_ALLOW_CPU", setting)
    server.default_deps()
    assert seen == [allowed]


def test_another_cpu_setting_is_an_error(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "qwen_embedder", lambda allow_cpu: None)
    monkeypatch.setenv("TAROT_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("TAROT_EMBED_ALLOW_CPU", "yes")
    with pytest.raises(ValueError, match="must be 0 or 1, not 'yes'"):
        server.default_deps()


def start_mcp_server(setting, *arguments):
    env = {k: v for k, v in os.environ.items() if k != "TAROT_EMBED_ALLOW_CPU"}
    if setting is not None:
        env["TAROT_EMBED_ALLOW_CPU"] = setting
    return subprocess.run(
        [sys.executable, "-m", "tarot.mcp_server", *arguments],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize("arguments", [(), ("--http", "--port", "0")])
@pytest.mark.parametrize("setting", ["true", "2", ""])
def test_the_mcp_server_does_not_start_with_another_cpu_setting(setting, arguments):
    server_run = start_mcp_server(setting, *arguments)
    assert server_run.returncode == 2
    assert f"TAROT_EMBED_ALLOW_CPU must be 0 or 1, not {setting!r}" in server_run.stderr


@pytest.mark.parametrize("setting", [None, "0", "1"])
def test_the_mcp_server_starts_with_a_valid_cpu_setting(setting):
    server_run = start_mcp_server(setting)
    assert (server_run.returncode, server_run.stderr) == (0, "")
