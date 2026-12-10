"""Agent for generating code refactoring prompts and validating LLM responses."""

import ast
from dataclasses import dataclass
import logging
import re
from typing import Dict, Optional, Union

try:
    from .models import SmellType
    from .llm_client import LLMClient
except ImportError:
    from backend.models import SmellType
    from backend.llm_client import LLMClient

logger = logging.getLogger(__name__)

SMELL_INSTRUCTIONS: Dict[SmellType, str] = {
    SmellType.LONG_FUNCTION: (
        "Refactoring Goal: Extract helper functions to decompose this long function into clean, "
        "single-responsibility helper functions. Keep the main function's signature and external behavior identical."
    ),
    SmellType.HIGH_COMPLEXITY: (
        "Refactoring Goal: Reduce cyclomatic complexity below 10 by simplifying complex branching, "
        "using guard clauses and early returns, and decomposing complex boolean logic."
    ),
    SmellType.TOO_MANY_PARAMETERS: (
        "Refactoring Goal: Simplify parameters or group related parameters, while strictly preserving backwards "
        "compatibility so existing callers and unit tests continue to work without modification."
    ),
    SmellType.DEEP_NESTING: (
        "Refactoring Goal: Flatten deeply nested control structures (if/for/while/try/with). "
        "Use early returns, guard clauses, and inverted condition checks to keep nesting depth <= 3."
    ),
    SmellType.DUPLICATE_CODE: (
        "Refactoring Goal: Extract shared logic into a clean, reusable helper function "
        "while preserving the original function interface."
    ),
}

SYSTEM_PROMPT = """You are an expert Python code refactoring agent.
Your mission is to resolve detected code smells while ensuring 100% functional equivalence and preserving all existing behavior.

STRICT RULES:
1. Preserve external behaviour and the public signature (same function name, same arguments and return values).
2. Do NOT add any new third-party dependencies or imports not already present in the context.
3. Keep the function name exactly as it was.
4. Return ONLY the complete replacement Python code (the refactored function and any necessary helper functions) inside a single ```python ... ``` code block.
5. Do NOT include markdown explanations, conversational preamble, or follow-up text outside the code block.
"""


@dataclass
class RefactorResult:
    """Result of an autonomous refactoring attempt."""
    new_code: str
    attempt_number: int
    raw_response: str
    is_valid_ast: bool
    error: Optional[str] = None


def extract_context_from_source(source: str, start_line: int, end_line: int) -> str:
    """Extract module-level imports and enclosing class header for context."""
    lines = source.splitlines()
    imports: list[str] = []
    class_def: Optional[str] = None

    for i, line in enumerate(lines):
        line_num = i + 1
        stripped = line.strip()
        if stripped.startswith("import ") or stripped.startswith("from "):
            imports.append(line)
        if line_num < start_line and stripped.startswith("class ") and stripped.endswith(":"):
            class_def = line

    context_parts: list[str] = []
    if imports:
        context_parts.append("# Module imports:\n" + "\n".join(imports))
    if class_def:
        context_parts.append(f"# Enclosing class:\n{class_def}")

    return "\n\n".join(context_parts)


def extract_code_block(response_text: str) -> Optional[str]:
    """Extract python source from a markdown code block and check AST validity."""
    if not response_text or not response_text.strip():
        return None

    # Find ```python ... ``` or ``` ... ```
    match = re.search(r"```(?:python)?\s*([\s\S]*?)```", response_text)
    if match:
        code = match.group(1).strip()
    else:
        # Fallback if model omitted code block but returned python code
        stripped = response_text.strip()
        if stripped.startswith("def ") or stripped.startswith("async def "):
            code = stripped
        else:
            return None

    if not code:
        return None

    try:
        ast.parse(code)
        return code
    except SyntaxError as e:
        logger.warning("Extracted code failed AST parsing: %s", e)
        return None


def generate_refactor(
    llm_client: LLMClient,
    smell_type: Union[SmellType, str],
    smell_description: str,
    function_source: str,
    context: str = "",
    attempt_number: int = 1,
    previous_code: Optional[str] = None,
    test_failure: Optional[str] = None,
) -> RefactorResult:
    """
    Build a specialized refactoring prompt, invoke LLM, and parse replacement code.
    """
    # Coerce smell type
    if isinstance(smell_type, str):
        try:
            smell_enum = SmellType(smell_type)
        except ValueError:
            smell_enum = SmellType.LONG_FUNCTION
    else:
        smell_enum = smell_type

    instruction = SMELL_INSTRUCTIONS.get(
        smell_enum,
        "Refactoring Goal: Clean up and refactor the function while preserving its behavior and signature.",
    )

    prompt_parts = [
        f"SMELL TYPE: {smell_enum.value}",
        f"DESCRIPTION: {smell_description}",
        f"\nSPECIFIC INSTRUCTION:\n{instruction}",
    ]

    if context:
        prompt_parts.append(f"\nCONTEXT:\n{context}")

    prompt_parts.append(f"\nORIGINAL FUNCTION SOURCE:\n```python\n{function_source}\n```")

    if attempt_number > 1 and test_failure:
        prompt_parts.append(
            f"\nATTEMPT #{attempt_number} (RETRY):\n"
            f"Your previous refactoring attempt failed tests with error output:\n"
            f"----------------------------------------\n"
            f"{test_failure}\n"
            f"----------------------------------------\n"
        )
        if previous_code:
            prompt_parts.append(
                f"Previous refactored code was:\n```python\n{previous_code}\n```\n"
            )
        prompt_parts.append(
            "Please fix the error so all tests pass while resolving the original smell. "
            "Return ONLY the replacement code inside a single ```python ... ``` block."
        )

    user_prompt = "\n".join(prompt_parts)

    try:
        raw_response = llm_client.generate(SYSTEM_PROMPT, user_prompt)
    except Exception as e:
        logger.error("LLM generation failed on attempt %d: %s", attempt_number, e)
        return RefactorResult(
            new_code="",
            attempt_number=attempt_number,
            raw_response=str(e),
            is_valid_ast=False,
            error=str(e),
        )

    code = extract_code_block(raw_response)
    if code is None:
        return RefactorResult(
            new_code="",
            attempt_number=attempt_number,
            raw_response=raw_response,
            is_valid_ast=False,
            error="Response contained invalid or empty Python code.",
        )

    return RefactorResult(
        new_code=code,
        attempt_number=attempt_number,
        raw_response=raw_response,
        is_valid_ast=True,
    )
