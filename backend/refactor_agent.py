"""
RepoRefine - Refactor Agent Module (Module 3)
Builds smell-specific prompts, incorporates surrounding file context,
invokes the LLM client, extracts and validates code blocks with ast.parse,
and incorporates test error feedback across retry attempts.
"""

import ast
import logging
import re
from typing import Any, Dict, Optional

# Safe import for LLMClient
try:
    from backend.llm_client import LLMClient, get_llm_client
except ImportError:
    from llm_client import LLMClient, get_llm_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Smell-Specific Refactoring Strategies
# ---------------------------------------------------------------------------
STRATEGY_TEMPLATES = {
    "long_function": (
        "Extract cohesive helper functions from this long method to improve readability. "
        "Keep the original function name and signature intact as the orchestrator."
    ),
    "high_complexity": (
        "Simplify complex conditional logic, apply early returns, remove deep branching, "
        "and flatten logic to significantly reduce cyclomatic complexity."
    ),
    "too_many_parameters": (
        "Group related parameters into a dictionary or structured configuration parameter, "
        "or provide sensible defaults, while keeping the function signature compatible."
    ),
    "deep_nesting": (
        "Flatten nested control structures (if/for/while/try/with) using guard clauses, "
        "early returns, and inverted conditional checks to reduce indentation depth."
    ),
    "duplicate_code": (
        "Extract identical logic into a reusable helper function and replace repeated code "
        "with calls to the extracted helper."
    ),
    "default": (
        "Refactor this function to improve code clarity and maintainability while preserving "
        "its exact behavior and public interface."
    ),
}

SYSTEM_PROMPT = """You are an expert autonomous Python refactoring assistant.
Your goal is to refactor Python functions to eliminate code smells without breaking existing behavior or tests.

STRICT CONSTRAINTS:
1. Preserve exact runtime behavior, return values, and side effects.
2. Maintain the public signature and the exact original function name.
3. Do NOT add new third-party dependencies or external imports.
4. Output ONLY the complete replacement Python code in a single ```python ... ``` block.
5. Do NOT include markdown explanations, conversation, or preamble outside the code block.
"""


# ---------------------------------------------------------------------------
# Context Extraction Helpers
# ---------------------------------------------------------------------------
def extract_file_imports(full_file_source: str) -> str:
    """
    Extracts module-level import statements from a Python file to provide context.
    """
    imports = []
    try:
        tree = ast.parse(full_file_source)
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                # Retrieve source segment of the import
                lines = full_file_source.splitlines()
                start = node.lineno - 1
                end = getattr(node, "end_lineno", node.lineno)
                imports.append("\n".join(lines[start:end]))
    except Exception as e:
        logger.debug(f"Failed to parse imports from source: {e}")

    return "\n".join(imports)


def extract_function_source(full_file_source: str, start_line: int, end_line: int) -> str:
    """
    Extracts the function source code by line range (1-indexed).
    """
    lines = full_file_source.splitlines()
    start_idx = max(0, start_line - 1)
    end_idx = min(len(lines), end_line)
    return "\n".join(lines[start_idx:end_idx])


# ---------------------------------------------------------------------------
# Code Block Extraction & AST Validation
# ---------------------------------------------------------------------------
def extract_code_block(raw_response: str) -> Optional[str]:
    """
    Extracts the python code block from an LLM response and validates it with ast.parse.
    Returns None if the block is empty or contains syntax errors.
    """
    if not raw_response or not raw_response.strip():
        return None

    # Match ```python ... ``` or generic ``` ... ```
    match = re.search(r"```(?:python)?\s*\n(.*?)```", raw_response, re.DOTALL | re.IGNORECASE)
    if match:
        code = match.group(1).strip()
    else:
        # If no code fence, check if raw response is pure python code
        code = raw_response.strip()

    if not code:
        return None

    try:
        # Validate syntax
        ast.parse(code)
        return code
    except SyntaxError as err:
        logger.warning(f"Extracted code failed ast.parse validation: {err}")
        return None


# ---------------------------------------------------------------------------
# Refactor Agent
# ---------------------------------------------------------------------------
class RefactorAgent:
    """
    Orchestrates prompting the LLM with code smell metadata, surrounding imports,
    and retry error feedback to generate validated refactorings.
    """
    def __init__(self, client: Optional[LLMClient] = None):
        self.client = client or get_llm_client()

    def build_user_prompt(
        self,
        smell_type: str,
        smell_description: str,
        function_source: str,
        file_context: str = "",
        function_name: Optional[str] = None,
        previous_attempt: Optional[str] = None,
        error_feedback: Optional[str] = None,
    ) -> str:
        """
        Builds the detailed user prompt with context and retry instructions.
        """
        strategy = STRATEGY_TEMPLATES.get(smell_type, STRATEGY_TEMPLATES["default"])

        prompt_parts = [
            f"### CODE SMELL DETECTED: {smell_type}",
            f"Description: {smell_description}",
            f"Strategy: {strategy}",
        ]

        if function_name:
            prompt_parts.append(f"Target Function: {function_name}")

        if file_context.strip():
            prompt_parts.append(f"### MODULE CONTEXT (IMPORTS):\n```python\n{file_context.strip()}\n```")

        prompt_parts.append(f"### ORIGINAL FUNCTION SOURCE:\n```python\n{function_source.strip()}\n```")

        # Include retry error feedback if this is a subsequent attempt
        if previous_attempt and error_feedback:
            prompt_parts.append(
                "### PREVIOUS REFACTORING ATTEMPT (FAILED TESTS):\n"
                f"```python\n{previous_attempt.strip()}\n```\n"
                f"### TEST FAILURE DIAGNOSTICS:\n{error_feedback.strip()}\n\n"
                "Fix the mistakes in the previous attempt so all regression tests pass!"
            )

        prompt_parts.append(
            "Return ONLY the complete updated replacement code for this function in a single ```python code block."
        )

        return "\n\n".join(prompt_parts)

    def refactor(
        self,
        smell_type: str,
        smell_description: str,
        function_source: str,
        file_context: str = "",
        function_name: Optional[str] = None,
        attempt_number: int = 1,
        previous_attempt: Optional[str] = None,
        error_feedback: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Generates a refactoring attempt for a given code smell.
        Returns a dictionary with status, new_source, attempt_number, and raw_response.
        """
        user_prompt = self.build_user_prompt(
            smell_type=smell_type,
            smell_description=smell_description,
            function_source=function_source,
            file_context=file_context,
            function_name=function_name,
            previous_attempt=previous_attempt,
            error_feedback=error_feedback,
        )

        try:
            raw_response = self.client.generate(SYSTEM_PROMPT, user_prompt)
        except Exception as e:
            logger.error(f"LLM generation failed: {e}")
            return {
                "success": False,
                "new_source": None,
                "attempt_number": attempt_number,
                "raw_response": str(e),
                "error": f"LLM client error: {e}",
            }

        extracted_code = extract_code_block(raw_response)
        if not extracted_code:
            return {
                "success": False,
                "new_source": None,
                "attempt_number": attempt_number,
                "raw_response": raw_response,
                "error": "Failed to extract valid Python code from LLM response (syntax error or empty).",
            }

        return {
            "success": True,
            "new_source": extracted_code,
            "attempt_number": attempt_number,
            "raw_response": raw_response,
            "error": None,
        }
