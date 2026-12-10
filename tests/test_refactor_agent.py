"""Tests for Module 3: Refactor Agent."""

import pytest
from backend.models import SmellType
from backend.llm_client import MockClient
from backend.refactor_agent import (
    extract_code_block,
    extract_context_from_source,
    generate_refactor,
)


def test_extract_code_block_valid():
    text = (
        "Here is the refactored function:\n"
        "```python\n"
        "def add(a, b):\n"
        "    return a + b\n"
        "```\n"
        "Hope this helps!"
    )
    code = extract_code_block(text)
    assert code is not None
    assert "def add(a, b):" in code
    assert "return a + b" in code


def test_extract_code_block_invalid_syntax():
    text = "```python\ndef broken(:\n```"
    code = extract_code_block(text)
    assert code is None


def test_extract_code_block_empty():
    assert extract_code_block("") is None
    assert extract_code_block("```python\n\n```") is None


def test_extract_context():
    source = (
        "import os\n"
        "from typing import List\n"
        "\n"
        "class Calculator:\n"
        "    def calculate(self, x):\n"
        "        return x * 2\n"
    )
    context = extract_context_from_source(source, start_line=5, end_line=6)
    assert "import os" in context
    assert "from typing import List" in context
    assert "class Calculator:" in context


def test_generate_refactor_success():
    client = MockClient()
    func_source = "def process(items):\n    return [i * 2 for i in items]"

    result = generate_refactor(
        llm_client=client,
        smell_type=SmellType.LONG_FUNCTION,
        smell_description="Function is too long",
        function_source=func_source,
        attempt_number=1,
    )

    assert result.is_valid_ast is True
    assert result.attempt_number == 1
    assert "def process" in result.new_code
    assert "# Refactored by MockClient" in result.new_code


def test_generate_refactor_retry_includes_failure():
    recorded_prompt = {}

    class RecordingClient(MockClient):
        def generate(self, system_prompt, user_prompt):
            recorded_prompt["user"] = user_prompt
            return super().generate(system_prompt, user_prompt)

    client = RecordingClient()
    generate_refactor(
        llm_client=client,
        smell_type=SmellType.HIGH_COMPLEXITY,
        smell_description="Complexity is 15",
        function_source="def calc(): pass",
        attempt_number=2,
        previous_code="def calc(): return 0",
        test_failure="AssertionError: Expected 42 but got 0",
    )

    user_prompt = recorded_prompt.get("user", "")
    assert "ATTEMPT #2 (RETRY)" in user_prompt
    assert "AssertionError: Expected 42 but got 0" in user_prompt
    assert "def calc(): return 0" in user_prompt


def test_generate_refactor_invalid_ast_from_llm():
    class BrokenClient(MockClient):
        def generate(self, system_prompt, user_prompt):
            return "```python\ndef totally_broken(\n```"

    client = BrokenClient()
    result = generate_refactor(
        llm_client=client,
        smell_type=SmellType.DEEP_NESTING,
        smell_description="Nesting depth 5",
        function_source="def nested(): pass",
    )

    assert result.is_valid_ast is False
    assert result.new_code == ""
    assert result.error is not None
