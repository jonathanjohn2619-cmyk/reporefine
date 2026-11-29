"""
Unit tests for Module 2: LLM Client (backend/llm_client.py)
"""

import os
from unittest.mock import MagicMock, patch
import pytest
import requests

from backend.llm_client import (
    LLMClient,
    MockClient,
    OllamaClient,
    GeminiClient,
    get_llm_client,
    retry_with_backoff,
)


def test_mock_client_default():
    client = MockClient()
    user_prompt = "```python\ndef add(a, b):\n    return a + b\n```"
    result = client.generate(system_prompt="Refactor this", user_prompt=user_prompt)

    assert "```python" in result
    assert "# [RepoRefine Mock Refactored]" in result
    assert "def add(a, b):" in result


def test_mock_client_broken_mode():
    client = MockClient(broken_mode=True)
    result = client.generate(system_prompt="", user_prompt="def foo(): pass")

    assert "broken_generated_code" in result


def test_retry_with_backoff_success_after_failure():
    attempts = 0

    @retry_with_backoff(max_retries=3, initial_delay=0.01)
    def flaky_call():
        nonlocal attempts
        attempts += 1
        if attempts < 2:
            raise requests.exceptions.RequestException("Temporary failure")
        return "success"

    result = flaky_call()
    assert result == "success"
    assert attempts == 2


def test_retry_with_backoff_exhausted():
    @retry_with_backoff(max_retries=2, initial_delay=0.01)
    def always_fails():
        raise ValueError("Permanent failure")

    with pytest.raises(ValueError, match="Permanent failure"):
        always_fails()


def test_ollama_client_success():
    client = OllamaClient(base_url="http://mock-ollama:11434", model_name="test-coder", timeout=5)

    mock_resp = MagicMock()
    mock_resp.json.return_value = {"response": "def refactored(): pass"}
    mock_resp.raise_for_status = MagicMock()

    with patch("requests.post", return_value=mock_resp) as mock_post:
        res = client.generate("system instructions", "user prompt")
        assert res == "def refactored(): pass"

        mock_post.assert_called_once()
        args, kwargs = mock_post.call_args
        assert args[0] == "http://mock-ollama:11434/api/generate"
        assert kwargs["json"]["model"] == "test-coder"
        assert kwargs["json"]["system"] == "system instructions"


def test_gemini_client_missing_key():
    with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=True):
        with pytest.raises(ValueError, match="GEMINI_API_KEY is not set"):
            GeminiClient(api_key="")


def test_factory_function():
    with patch.dict(os.environ, {"LLM_PROVIDER": "mock"}):
        client = get_llm_client()
        assert isinstance(client, MockClient)

    with patch.dict(os.environ, {"LLM_PROVIDER": "ollama"}):
        client = get_llm_client()
        assert isinstance(client, OllamaClient)
