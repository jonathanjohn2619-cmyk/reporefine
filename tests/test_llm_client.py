"""Tests for Module 2: LLM Client."""

import os
from unittest.mock import MagicMock, patch
import pytest
import requests

from backend.llm_client import (
    GeminiClient,
    LLMError,
    MockClient,
    OllamaClient,
    get_llm_client,
    retry_with_backoff,
)


def test_mock_client_generation():
    client = MockClient()
    system_prompt = "You are a code refactoring assistant."
    user_prompt = "```python\ndef calculate(a, b):\n    return a + b\n```"

    response = client.generate(system_prompt, user_prompt)
    assert "```python" in response
    assert "# Refactored by MockClient" in response
    assert "def calculate" in response


def test_mock_client_force_flags():
    client = MockClient()

    # Broken syntax flag
    broken_resp = client.generate("", "Please refactor FORCE_BROKEN_SYNTAX")
    assert "def broken_function(" in broken_resp

    # Failing tests flag
    failing_resp = client.generate("", "Please refactor FORCE_FAILING_TESTS")
    assert "raise AssertionError" in failing_resp


def test_get_llm_client_factory(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    client = get_llm_client()
    assert isinstance(client, MockClient)

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    client = get_llm_client()
    assert isinstance(client, OllamaClient)

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    client = get_llm_client()
    assert isinstance(client, GeminiClient)


def test_retry_decorator_success_after_failure():
    calls = 0

    @retry_with_backoff(max_retries=3, initial_delay=0.01, backoff_factor=1.0)
    def flaky_func():
        nonlocal calls
        calls += 1
        if calls < 2:
            raise requests.ConnectionError("Temporary network issue")
        return "success"

    result = flaky_func()
    assert result == "success"
    assert calls == 2


def test_retry_decorator_exhausts():
    @retry_with_backoff(max_retries=2, initial_delay=0.01, backoff_factor=1.0)
    def always_fails():
        raise requests.Timeout("Connection timed out")

    with pytest.raises(requests.Timeout):
        always_fails()
