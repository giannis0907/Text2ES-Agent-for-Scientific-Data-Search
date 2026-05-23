from __future__ import annotations

from infrastructure.llm_client import OpenAICompatibleLLMClient


def test_auto_response_format_uses_json_schema_for_openai_compatible_base_url() -> None:
    client = OpenAICompatibleLLMClient(
        api_key="test-key",
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
        response_format="auto",
        timeout_seconds=1,
        max_retries=0,
    )

    payload = client._response_format_payload({"type": "object"})

    assert payload == {
        "type": "json_schema",
        "json_schema": {
            "name": "text2es_llm_plan",
            "strict": False,
            "schema": {"type": "object"},
        },
    }


def test_auto_response_format_uses_json_object_for_deepseek() -> None:
    client = OpenAICompatibleLLMClient(
        api_key="test-key",
        base_url="https://api.deepseek.com",
        model="deepseek-v4-flash",
        response_format="auto",
        timeout_seconds=1,
        max_retries=0,
    )

    payload = client._response_format_payload({"type": "object"})

    assert payload == {"type": "json_object"}
