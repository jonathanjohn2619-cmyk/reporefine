"""LLM client abstractions and implementations for RepoRefine."""

from abc import ABC, abstractmethod
import logging
import os
import re
import time
from typing import Any, Dict, Optional

import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Raised when an LLM provider fails to generate a response."""
    pass


def retry_with_backoff(
    max_retries: int = 3,
    initial_delay: float = 1.0,
    backoff_factor: float = 2.0,
):
    """Decorator to retry API calls on transient network/rate-limit errors."""
    def decorator(func):
        def wrapper(*args, **kwargs):
            delay = initial_delay
            last_err = None
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except (requests.RequestException, LLMError, TimeoutError) as e:
                    last_err = e
                    if attempt == max_retries:
                        logger.error("LLM call failed after %d attempts: %s", max_retries, e)
                        raise
                    logger.warning("LLM call attempt %d failed: %s. Retrying in %.1fs...", attempt, e, delay)
                    time.sleep(delay)
                    delay *= backoff_factor
                except Exception as e:
                    # Non-retryable error
                    logger.error("Non-retryable error in LLM call: %s", e)
                    raise
            raise last_err or LLMError("LLM generation failed")
        return wrapper
    return decorator


class LLMClient(ABC):
    """Abstract interface for all LLM providers."""

    @abstractmethod
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        """Generate response given system and user prompts."""
        pass


class MockClient(LLMClient):
    """
    Mock LLM client for offline development, automated tests, and demos.
    Returns the input function with a refactoring comment added.
    """

    def __init__(self, comment: str = "# Refactored by MockClient") -> None:
        self.comment = comment

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        # Check for test control flags
        if "FORCE_BROKEN_SYNTAX" in user_prompt:
            return "```python\ndef broken_function(\n    this is invalid python syntax\n```"

        if "FORCE_FAILING_TESTS" in user_prompt:
            return (
                "```python\n"
                "def failing_replacement(*args, **kwargs):\n"
                "    raise AssertionError('Intentionally broken for retry test')\n"
                "```"
            )

        # Extract code block if provided in prompt
        code_match = re.search(r"```(?:python)?\s*([\s\S]*?)```", user_prompt)
        if code_match:
            original_code = code_match.group(1).strip()
        else:
            # Fallback to finding function definition in prompt
            func_match = re.search(r"(def\s+[\s\S]+)", user_prompt)
            original_code = func_match.group(1).strip() if func_match else "def refactored():\n    pass"

        lines = original_code.splitlines()
        if lines:
            # Inject comment inside function body or above
            first_line = lines[0]
            rest = lines[1:]
            refactored = f"{first_line}\n    {self.comment}\n" + "\n".join(rest)
        else:
            refactored = f"{self.comment}\n{original_code}"

        return f"```python\n{refactored}\n```"


class OllamaClient(LLMClient):
    """Client for local Ollama instances (e.g. qwen2.5-coder, codellama)."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 60,
    ) -> None:
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")).rstrip("/")
        self.model = model or os.getenv("OLLAMA_MODEL", "qwen2.5-coder")
        self.timeout = int(os.getenv("OLLAMA_TIMEOUT", str(timeout)))

    @retry_with_backoff(max_retries=3)
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "options": {"temperature": 0.2},
        }

        try:
            resp = requests.post(url, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
            return data.get("message", {}).get("content", "")
        except requests.RequestException as e:
            logger.error("Ollama request failed: %s", e)
            raise LLMError(f"Ollama request error: {e}") from e


class GeminiClient(LLMClient):
    """Client for Google Gemini (google-generativeai or REST API fallback)."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 60,
    ) -> None:
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "")
        self.model_name = model or os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
        self.timeout = int(os.getenv("GEMINI_TIMEOUT", str(timeout)))

        if not self.api_key:
            logger.warning("GEMINI_API_KEY is not set. Gemini calls will fail unless provided in .env.")

        self._has_sdk = False
        try:
            import google.generativeai as genai
            genai.configure(api_key=self.api_key)
            self._genai = genai
            self._has_sdk = True
        except Exception as e:
            logger.info("Using REST API for Gemini (SDK not loaded: %s)", e)

    @retry_with_backoff(max_retries=3)
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        if not self.api_key:
            raise LLMError("Cannot call Gemini: GEMINI_API_KEY is missing in environment.")

        # Try SDK first if available
        if self._has_sdk:
            try:
                model = self._genai.GenerativeModel(
                    model_name=self.model_name,
                    system_instruction=system_prompt,
                )
                response = model.generate_content(
                    user_prompt,
                    generation_config={"temperature": 0.2},
                )
                return response.text or ""
            except Exception as e:
                logger.warning("Gemini SDK call failed, falling back to REST: %s", e)

        # Direct REST API fallback
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent?key={self.api_key}"
        )
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": f"SYSTEM INSTRUCTIONS:\n{system_prompt}\n\nUSER PROMPT:\n{user_prompt}"}
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.2},
        }

        try:
            resp = requests.post(endpoint, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
            candidates = data.get("candidates", [])
            if not candidates:
                return ""
            parts = candidates[0].get("content", {}).get("parts", [])
            return parts[0].get("text", "") if parts else ""
        except requests.RequestException as e:
            logger.error("Gemini REST request error: %s", e)
            raise LLMError(f"Gemini API request failed: {e}") from e


def get_llm_client() -> LLMClient:
    """Instantiate and return the configured LLM client based on LLM_PROVIDER in .env."""
    load_dotenv()
    provider = os.getenv("LLM_PROVIDER", "mock").lower().strip()

    if provider == "gemini":
        return GeminiClient()
    elif provider == "ollama":
        return OllamaClient()
    elif provider == "mock":
        return MockClient()
    else:
        logger.warning("Unknown LLM_PROVIDER '%s'. Defaulting to MockClient.", provider)
        return MockClient()
