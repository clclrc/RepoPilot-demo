from __future__ import annotations

import json
from pathlib import Path

from app.config import AppConfig
from app.llm.client import LLMClient


class FakeHTTPResponse:
    def __init__(self, payload: dict):
        self.text = json.dumps(payload)

    def raise_for_status(self) -> None:
        return None


def test_llm_client_uses_configured_timeout(monkeypatch):
    captured: dict[str, object] = {}

    def fake_post(url, data, headers, timeout):
        captured["url"] = url
        captured["timeout"] = timeout
        return FakeHTTPResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": '{"task_type":"feature_add","goal":"x","search_queries":[],"candidate_paths":[],"validation_command":"pytest"}'
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("app.llm.client.requests.post", fake_post)
    client = LLMClient(
        AppConfig(
            root_dir=Path("/tmp/repopilot"),
            siliconflow_api_key="test-key",
            siliconflow_base_url="https://example.com/v1",
            siliconflow_model="test-model",
            max_file_lines=50,
            max_search_hits=10,
            command_timeout=30,
            llm_timeout=240,
        )
    )

    result = client.chat_json("system", "user")

    assert captured["timeout"] == 240
    assert captured["url"] == "https://example.com/v1/chat/completions"
    assert result["task_type"] == "feature_add"


def test_llm_client_parses_json_with_control_characters(monkeypatch):
    def fake_post(url, data, headers, timeout):
        return FakeHTTPResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": '{"reason":"line one\nline two","files":[],"summary":"ok"}'
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("app.llm.client.requests.post", fake_post)
    client = LLMClient(
        AppConfig(
            root_dir=Path("/tmp/repopilot"),
            siliconflow_api_key="test-key",
            siliconflow_base_url="https://example.com/v1",
            siliconflow_model="test-model",
            max_file_lines=50,
            max_search_hits=10,
            command_timeout=30,
            llm_timeout=240,
        )
    )

    result = client.chat_json("system", "user")

    assert result["reason"] == "line one\nline two"


def test_llm_client_repairs_invalid_json_with_second_call(monkeypatch):
    calls = {"count": 0}

    def fake_post(url, data, headers, timeout):
        calls["count"] += 1
        content = "not valid json" if calls["count"] == 1 else '{"reason":"fixed","files":[]}'
        return FakeHTTPResponse({"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr("app.llm.client.requests.post", fake_post)
    client = LLMClient(
        AppConfig(
            root_dir=Path("/tmp/repopilot"),
            siliconflow_api_key="test-key",
            siliconflow_base_url="https://example.com/v1",
            siliconflow_model="test-model",
            max_file_lines=50,
            max_search_hits=10,
            command_timeout=30,
            llm_timeout=240,
        )
    )

    result = client.chat_json("system", "user")

    assert calls["count"] == 2
    assert result["reason"] == "fixed"


def test_llm_client_extracts_json_from_fenced_text():
    raw = "Here is JSON:\n```json\n{\"ok\": true}\n```"

    assert LLMClient._parse_json_content(raw) == {"ok": True}
