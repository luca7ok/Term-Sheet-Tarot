"""Client for a self-hosted OpenAI-compatible endpoint."""

import os
from typing import Any

import httpx

DEFAULT_URL = "http://localhost:8000/v1"
DEFAULT_MODEL = "Qwen/Qwen3.5-4B"


class LlmClient:
    def __init__(self, http: httpx.Client | None = None) -> None:
        # trust_env=False: document text must not be routed through an environment proxy
        self._http = http or httpx.Client(timeout=60, trust_env=False)
        self._url = os.environ.get("TAROT_LLM_URL", DEFAULT_URL).rstrip("/")
        self._model = os.environ.get("TAROT_LLM_MODEL", DEFAULT_MODEL)

    def complete_json(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        """Return the raw model content; the caller validates it."""
        url = f"{self._url}/chat/completions"
        body = {
            "model": self._model,
            "messages": messages,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "reply", "schema": schema, "strict": True},
            },
        }
        try:
            response = self._http.post(url, json=body)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content:
                raise ValueError("message content is empty or not text")
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise LlmError(f"LLM request to {url} failed: {error}") from error
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LlmError(f"LLM at {url} sent an unexpected response: {error!r}") from error
        return content


class LlmError(RuntimeError):
    """The endpoint failed; this says nothing about the document."""
