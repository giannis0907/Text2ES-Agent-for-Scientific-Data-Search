from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Protocol

from domain.errors import BadRequestError, ExternalServiceError


class LLMClient(Protocol):
    def generate_json(
        self,
        *,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any],
    ) -> dict[str, Any]:
        raise NotImplementedError


class OpenAICompatibleLLMClient:
    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str,
        model: str | None,
        response_format: str,
        timeout_seconds: float,
        max_retries: int,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.response_format = (response_format or "auto").strip().lower()
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)

    def generate_json(
        self,
        *,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any],
    ) -> dict[str, Any]:
        if not self.api_key:
            raise BadRequestError("LLM_API_KEY is not configured")
        if not self.model:
            raise BadRequestError("LLM_MODEL is not configured")

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "response_format": self._response_format_payload(response_schema),
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                    body = json.loads(response.read().decode("utf-8"))
                content = body["choices"][0]["message"]["content"]
                if not isinstance(content, str):
                    raise ValueError("LLM message content is not a string")
                parsed = json.loads(content)
                if not isinstance(parsed, dict):
                    raise ValueError("LLM output is not a JSON object")
                return parsed
            except (
                urllib.error.URLError,
                urllib.error.HTTPError,
                TimeoutError,
                KeyError,
                ValueError,
                json.JSONDecodeError,
            ) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(min(0.5 * (attempt + 1), 2.0))

        raise ExternalServiceError(
            "Failed to call OpenAI-compatible LLM",
            details={"reason": str(last_error) if last_error else "unknown"},
        )

    def _response_format_payload(self, response_schema: dict[str, Any]) -> dict[str, Any]:
        if self._uses_json_object_response_format():
            return {"type": "json_object"}
        return {
            "type": "json_schema",
            "json_schema": {
                "name": "text2es_llm_plan",
                "strict": False,
                "schema": response_schema,
            },
        }

    def _uses_json_object_response_format(self) -> bool:
        if self.response_format == "json_object":
            return True
        if self.response_format == "json_schema":
            return False
        return "api.deepseek.com" in self.base_url.lower()
