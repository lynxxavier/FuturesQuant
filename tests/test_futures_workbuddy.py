"""Local gateway tests. These never contact WorkBuddy or use real credentials."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from quantaalpha.futures.agent import _llm_proposals
from quantaalpha.futures.config import _agent_settings


def test_gateway_requires_model_and_excludes_secrets(tmp_path):
    with pytest.raises(ValueError, match="agent.model"):
        _agent_settings({"agent": {"provider": "workbuddy"}}, tmp_path)
    with pytest.raises(ValueError, match="api_key"):
        _agent_settings({"agent": {"provider": "workbuddy", "api_key": "demo"}}, tmp_path)


def test_workbuddy_is_one_local_chat_request(monkeypatch):
    from quantaalpha.llm import workbuddy

    monkeypatch.setenv("FUTURESQUANT_WORKBUDDY_KEY", "synthetic-only")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://invalid.example")
    sdk = MagicMock()
    monkeypatch.setattr(workbuddy.openai, "OpenAI", sdk)
    transport = MagicMock()
    monkeypatch.setattr(workbuddy.openai, "DefaultHttpxClient", transport)
    candidate = {"name": "oi", "expressions": {"interest": "RANK($open_interest)"}}
    choice = SimpleNamespace(
        finish_reason="stop", message=SimpleNamespace(content=json.dumps({"candidates": [candidate]})),
    )
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    create.return_value = SimpleNamespace(choices=[choice])
    result = _llm_proposals({"market": ["SHFE"]}, provider="workbuddy", model="local-test")
    assert result == [candidate]
    transport.assert_called_once_with(trust_env=False, follow_redirects=False)
    assert sdk.call_args.kwargs["base_url"] == "http://127.0.0.1:7864/v1"
    assert sdk.call_args.kwargs["max_retries"] == 0
    assert sdk.call_args.kwargs["api_key"] == "synthetic-only"
    create.assert_called_once()
    assert create.call_args.kwargs["model"] == "local-test"
    assert "synthetic-only" not in str(create.call_args)
    choice.finish_reason = "length"
    with pytest.raises(ValueError, match="truncated"):
        _llm_proposals({}, provider="workbuddy", model="local-test")
    assert create.call_count == 2


def test_workbuddy_no_fallback_on_gateway_error(monkeypatch):
    from quantaalpha.llm import workbuddy

    monkeypatch.setenv("FUTURESQUANT_WORKBUDDY_KEY", "synthetic-only")
    sdk = MagicMock(side_effect=workbuddy.openai.OpenAIError("synthetic-only"))
    monkeypatch.setattr(workbuddy.openai, "OpenAI", sdk)
    with pytest.raises(ValueError, match="gateway") as exc:
        _llm_proposals({}, provider="workbuddy", model="local-test")
    assert "synthetic-only" not in str(exc.value)
    sdk.assert_called_once()
