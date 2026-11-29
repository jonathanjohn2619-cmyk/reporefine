"""
RepoRefine - LLM Client Module (Module 2)
Provides an abstract LLM interface with concrete implementations for Gemini, Ollama,
and a Mock client for testing and offline execution. Features exponential backoff,
timeout controls, and environment-driven provider configuration.
"""

import os
import re
import time
import logging
from abc import ABC, abstractmethod
from typing import Callable, Optional

import requests
from dotenv import load_dotenv

# Load .env configuration
load_dotenv()

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Retry Decorator with Exponential Backoff
# ---------------------------------------------------------------------------
def retry_with_backoff(
    max_retries: int = 3,
    initial_delay: float = 1.0,
    backoff_factor: float = 2.0,
    exceptions: tuple = (Exception,)
):
    """
    Decorator that retries an operation with exponential backoff upon encountering
    specified exceptions (such as network timeouts or rate limits).
    """
    def decorator(func: Callable):
        def wrapper(*args, **kwargs):
            delay = initial_delay
            last_err = None
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as err:
                    last_err = err
                    if attempt == max_retries:
                        logger.error(f"[LLM] Failed after {max_retries} attempts: {err}")
                        raise err
                    logger.warning(
                        f"[LLM] Attempt {attempt}/{max_retries} failed: {err}. Retrying in {delay:.1f}s..."
                    )
                    time.sleep(delay)
                    delay *= backoff_factor
            if last_err:
                raise last_err
        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# Base LLM Client Interface
# ---------------------------------------------------------------------------
class LLMClient(ABC):
    """
    Abstract base class for all RepoRefine language model integrations.
    """

    @abstractmethod
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        """
        Submits prompt to language model and returns raw response string.
        """
        pass


# ---------------------------------------------------------------------------
# Mock LLM Client (Offline & Testing)
# ---------------------------------------------------------------------------
class MockClient(LLMClient):
    """
    Mock client returning the input function unchanged with a refactoring comment,
    ideal for offline development, integration tests, and demos.
    """
    def __init__(self, broken_mode: bool = False, custom_response: Optional[str] = None):
        self.broken_mode = broken_mode
        self.custom_response = custom_response

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        if self.custom_response:
            return self.custom_response

        if self.broken_mode:
            # Deliberately invalid syntax for testing failure/revert handling
            return "```python\ndef broken_generated_code(\n   return syntax_error\n```"

        # Extract function body from user_prompt
        fn_match = re.search(r"ORIGINAL FUNCTION SOURCE:\s*```(?:python)?\s*(.*?)```", user_prompt, re.DOTALL | re.IGNORECASE)
        if fn_match:
            code = fn_match.group(1).strip()
        else:
            blocks = re.findall(r"```(?:python)?\s*(.*?)```", user_prompt, re.DOTALL | re.IGNORECASE)
            if blocks:
                code = next((b.strip() for b in blocks if "def " in b), blocks[-1].strip())
            else:
                code = user_prompt.strip()

        # Prepend refactoring comment
        return f"```python\n# [RepoRefine Mock Refactored]\n{code}\n```"


# ---------------------------------------------------------------------------
# Ollama Client (Local Open Source LLM)
# ---------------------------------------------------------------------------
class OllamaClient(LLMClient):
    """
    Client for local Ollama instances (e.g. qwen2.5-coder, codellama).
    Communicates via local HTTP API at http://localhost:11434.
    """
    def __init__(
        self,
        base_url: Optional[str] = None,
        model_name: Optional[str] = None,
        timeout: int = 120
    ):
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")).rstrip("/")
        self.model = model_name or os.getenv("OLLAMA_MODEL", "qwen2.5-coder")
        self.timeout = int(os.getenv("LLM_TIMEOUT", str(timeout)))

    @retry_with_backoff(max_retries=3, initial_delay=1.0)
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        url = f"{self.base_url}/api/generate"
        payload = {
            "model": self.model,
            "system": system_prompt,
            "prompt": user_prompt,
            "stream": False,
        }

        try:
            resp = requests.post(url, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
            return data.get("response", "")
        except requests.exceptions.RequestException as err:
            logger.error(f"Ollama request error: {err}")
            raise err


# ---------------------------------------------------------------------------
# Gemini Client (Google Generative AI)
# ---------------------------------------------------------------------------
class GeminiClient(LLMClient):
    """
    Client for Google Gemini API (gemini-2.0-flash, gemini-1.5-flash).
    Uses google.generativeai with API key configured via GEMINI_API_KEY.
    """
    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
        timeout: int = 60
    ):
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "")
        if not self.api_key:
            raise ValueError(
                "GEMINI_API_KEY is not set. Please add GEMINI_API_KEY to your .env file "
                "or switch to LLM_PROVIDER=mock."
            )

        self.model_name = model_name or os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
        self.timeout = int(os.getenv("LLM_TIMEOUT", str(timeout)))

        import google.generativeai as genai
        genai.configure(api_key=self.api_key)
        self._genai = genai

    @retry_with_backoff(max_retries=3, initial_delay=2.0)
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        model = self._genai.GenerativeModel(
            model_name=self.model_name,
            system_instruction=system_prompt if system_prompt else None,
        )

        try:
            response = model.generate_content(
                user_prompt,
                request_options={"timeout": self.timeout}
            )
            return response.text or ""
        except Exception as err:
            logger.error(f"Gemini API generation error: {err}")
            raise err


# ---------------------------------------------------------------------------
# Factory Function
# ---------------------------------------------------------------------------
def get_llm_client(provider: Optional[str] = None) -> LLMClient:
    """
    Returns an LLMClient instance according to the requested provider
    or the LLM_PROVIDER environment variable ('mock' | 'ollama' | 'gemini').
    """
    chosen = (provider or os.getenv("LLM_PROVIDER", "mock")).strip().lower()

    if chosen == "gemini":
        return GeminiClient()
    elif chosen == "ollama":
        return OllamaClient()
    elif chosen == "mock":
        return MockClient()
    else:
        logger.warning(f"Unknown LLM_PROVIDER '{chosen}', falling back to MockClient.")
        return MockClient()
