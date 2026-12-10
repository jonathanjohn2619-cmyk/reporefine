"""
Unit tests for Module 3: Refactor Agent (backend/refactor_agent.py)
"""

import pytest
from backend.llm_client import MockClient
from backend.refactor_agent import (
    RefactorAgent,
    extract_code_block,
    extract_file_imports,
    extract_function_source,
    STRATEGY_TEMPLATES,
)


def test_extract_code_block_standard():
    raw = "Here is your refactored code:\n```python\ndef hello():\n    return 'world'\n```\nHope it helps!"
    extracted = extract_code_block(raw)
    assert extracted is not None
    assert "def hello():" in extracted
    assert "return 'world'" in extracted


def test_extract_code_block_no_language_tag():
    raw = "```\ndef compute(x):\n    return x * 2\n```"
    extracted = extract_code_block(raw)
    assert extracted is not None
    assert "def compute(x):" in extracted


def test_extract_code_block_raw_syntax():
    raw = "def raw_func():\n    return 42"
    extracted = extract_code_block(raw)
    assert extracted is not None
    assert "def raw_func():" in extracted


def test_extract_code_block_invalid_syntax():
    raw = "```python\ndef broken(:\n    pass\n```"
    extracted = extract_code_block(raw)
    assert extracted is None


def test_extract_code_block_empty():
    assert extract_code_block("") is None
    assert extract_code_block("   ") is None


def test_extract_file_imports():
    file_content = """import os
import sys
from typing import List, Dict

def foo():
    pass
"""
    imports = extract_file_imports(file_content)
    assert "import os" in imports
    assert "import sys" in imports
    assert "from typing import List, Dict" in imports
    assert "def foo():" not in imports


def test_extract_function_source():
    file_content = """# Header
def target():
    x = 1
    return x
# Footer"""
    func_src = extract_function_source(file_content, start_line=2, end_line=4)
    assert "def target():" in func_src
    assert "return x" in func_src
    assert "# Header" not in func_src
    assert "# Footer" not in func_src


def test_refactor_agent_success():
    client = MockClient()
    agent = RefactorAgent(client=client)

    result = agent.refactor(
        smell_type="long_function",
        smell_description="Function exceeds 40 lines",
        function_source="def long_fn():\n    return 1",
        file_context="import math",
        function_name="long_fn",
        attempt_number=1,
    )

    assert result["success"] is True
    assert result["attempt_number"] == 1
    assert "def long_fn():" in result["new_source"]
    assert result["error"] is None


def test_refactor_agent_broken_llm_output():
    client = MockClient(broken_mode=True)
    agent = RefactorAgent(client=client)

    result = agent.refactor(
        smell_type="high_complexity",
        smell_description="Cyclomatic complexity is 12",
        function_source="def complex_fn():\n    return 1",
        attempt_number=1,
    )

    assert result["success"] is False
    assert result["new_source"] is None
    assert "Failed to extract valid Python code" in result["error"]


def test_refactor_agent_retry_prompt():
    client = MockClient()
    agent = RefactorAgent(client=client)

    prompt = agent.build_user_prompt(
        smell_type="deep_nesting",
        smell_description="Nesting depth 5",
        function_source="def nested(): pass",
        previous_attempt="def nested_v1(): pass",
        error_feedback="AssertionError: 1 != 2",
    )

    assert "PREVIOUS REFACTORING ATTEMPT (FAILED TESTS)" in prompt
    assert "def nested_v1(): pass" in prompt
    assert "AssertionError: 1 != 2" in prompt
    assert STRATEGY_TEMPLATES["deep_nesting"] in prompt
