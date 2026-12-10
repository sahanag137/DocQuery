"""
generator.py

Provider-agnostic LLM generation clients for DocQuery using existing HTTPX.
Supports Groq (OpenAI-compatible default) and OpenRouter (optional rollback)
with explicit error classification, token ceilings, and Retry-After handling.
"""

import asyncio
import logging
import os
import random
from typing import Any, Dict, Optional

import httpx
from dotenv import load_dotenv

from app.core.config import settings

load_dotenv()

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Base error for LLM generation failures."""


class LLMConfigurationError(LLMError):
    """Raised when the selected LLM provider or API key is misconfigured."""


class LLMRateLimitError(LLMError):
    """Raised when upstream rate limits or daily quotas prevent completion."""

    def __init__(
        self,
        message: str,
        retry_after: Optional[float] = None,
        is_daily_limit: bool = False,
    ):
        super().__init__(message)
        self.retry_after = retry_after
        self.is_daily_limit = is_daily_limit


class LLMProviderError(LLMError):
    """Raised on upstream HTTP 4xx/5xx, timeout, or invalid payload errors."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


def _extract_error_message(response: httpx.Response) -> str:
    """Safely extract provider error text without leaking headers or secrets."""
    try:
        payload = response.json()
        err = payload.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code") or err.get("type")
            if msg:
                return str(msg).strip()
        if isinstance(err, str) and err.strip():
            return err.strip()
        if payload.get("detail"):
            return str(payload["detail"]).strip()
    except Exception:
        pass
    text = (response.text or "").strip()
    return text[:240] if text else f"HTTP {response.status_code}"


def _parse_retry_after(response: httpx.Response) -> Optional[float]:
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    try:
        val = float(raw.strip())
        return max(0.0, val)
    except ValueError:
        return None


def _is_daily_quota_error(message: str, retry_after: Optional[float], max_wait: float) -> bool:
    lower = (message or "").lower()
    daily_markers = (
        "tokens per day",
        "requests per day",
        "daily limit",
        "tpd",
        "rpd",
        "insufficient_quota",
        "exceeded your current quota",
    )
    if any(marker in lower for marker in daily_markers):
        return True
    if retry_after is not None and retry_after > max_wait:
        return True
    return False


class _BaseOpenAICompatibleGenerator:
    """Shared async OpenAI-compatible Chat Completions client via HTTPX."""

    provider_name: str = "LLM"

    def __init__(
        self,
        api_key: Optional[str],
        env_var_name: str,
        base_url: str,
        model: str,
        timeout_seconds: Optional[float] = None,
        max_retries: Optional[int] = None,
        max_retry_wait_seconds: Optional[float] = None,
        max_completion_tokens: Optional[int] = None,
    ):
        clean_key = (api_key or "").strip()
        if not clean_key:
            raise LLMConfigurationError(
                f"{env_var_name} is not set. Configure it in your backend environment."
            )

        self.api_key = clean_key
        self.model = (model or "").strip()
        if not self.model:
            raise LLMConfigurationError("LLM_MODEL cannot be empty.")

        clean_base = (base_url or "").strip().rstrip("/")
        if clean_base.endswith("/chat/completions"):
            self.url = clean_base
        else:
            self.url = f"{clean_base}/chat/completions"

        self.timeout_seconds = float(
            timeout_seconds if timeout_seconds is not None else settings.LLM_TIMEOUT_SECONDS
        )
        self.max_retries = max(
            0, int(max_retries if max_retries is not None else settings.LLM_MAX_RETRIES)
        )
        self.max_retry_wait_seconds = float(
            max_retry_wait_seconds
            if max_retry_wait_seconds is not None
            else settings.LLM_MAX_RETRY_WAIT_SECONDS
        )
        self.max_completion_tokens = max(
            128,
            int(
                max_completion_tokens
                if max_completion_tokens is not None
                else settings.LLM_MAX_COMPLETION_TOKENS
            ),
        )

    def _build_payload(self, prompt: str) -> Dict[str, Any]:
        return {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a document question-answering assistant. "
                        "Answer strictly using the supplied document context. "
                        "Do not invent information."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "temperature": 0.1,
            "max_tokens": self.max_completion_tokens,
        }

    async def generate(self, prompt: str) -> str:
        if not prompt or not prompt.strip():
            raise ValueError("Prompt cannot be empty")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = self._build_payload(prompt)

        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.post(self.url, headers=headers, json=payload)

                if response.status_code == 429:
                    detail = _extract_error_message(response)
                    retry_after = _parse_retry_after(response)
                    if _is_daily_quota_error(detail, retry_after, self.max_retry_wait_seconds):
                        raise LLMRateLimitError(
                            f"{self.provider_name} daily quota reached or wait window too long ({detail}).",
                            retry_after=retry_after,
                            is_daily_limit=True,
                        )
                    if attempt < self.max_retries:
                        wait_s = retry_after if retry_after is not None else (1.5 * (2**attempt))
                        wait_s = min(max(wait_s, 0.5), self.max_retry_wait_seconds)
                        wait_s += random.uniform(0.05, 0.35)
                        logger.warning(
                            "%s rate limit (429) on attempt %d/%d; retrying in %.2fs",
                            self.provider_name,
                            attempt + 1,
                            self.max_retries + 1,
                            wait_s,
                        )
                        await asyncio.sleep(wait_s)
                        continue
                    raise LLMRateLimitError(
                        f"{self.provider_name} rate limit reached ({detail}). Please wait briefly and try again.",
                        retry_after=retry_after,
                        is_daily_limit=False,
                    )

                if response.status_code in (401, 403):
                    raise LLMProviderError(
                        f"{self.provider_name} authentication failed ({response.status_code}). Check your configured API key.",
                        status_code=response.status_code,
                    )

                if response.status_code == 413:
                    detail = _extract_error_message(response)
                    raise LLMProviderError(
                        f"{self.provider_name} context exceeds per-minute token limit ({detail}).",
                        status_code=413,
                    )

                if response.status_code in (400, 404):
                    detail = _extract_error_message(response)
                    raise LLMProviderError(
                        f"{self.provider_name} rejected request/model '{self.model}' ({response.status_code}): {detail}",
                        status_code=response.status_code,
                    )

                if response.status_code >= 500:
                    detail = _extract_error_message(response)
                    if attempt < self.max_retries:
                        wait_s = min(1.0 * (2**attempt) + random.uniform(0.05, 0.3), 10.0)
                        logger.warning(
                            "%s server error %d; retrying in %.2fs",
                            self.provider_name,
                            response.status_code,
                            wait_s,
                        )
                        await asyncio.sleep(wait_s)
                        continue
                    raise LLMProviderError(
                        f"{self.provider_name} service error ({response.status_code}): {detail}",
                        status_code=response.status_code,
                    )

                response.raise_for_status()
                data = response.json()

                try:
                    answer = data["choices"][0]["message"]["content"]
                    if not isinstance(answer, str) or not answer.strip():
                        raise LLMProviderError(f"{self.provider_name} returned an empty response.")
                    return answer.strip()
                except (KeyError, IndexError, TypeError) as exc:
                    raise LLMProviderError(
                        f"Unexpected {self.provider_name} response format."
                    ) from exc

            except (LLMRateLimitError, LLMProviderError, LLMConfigurationError):
                raise
            except httpx.TimeoutException as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(min(1.0 * (attempt + 1), 3.0))
                    continue
                raise LLMProviderError(
                    f"{self.provider_name} request timed out after {self.timeout_seconds}s."
                ) from exc
            except httpx.RequestError as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(min(1.0 * (attempt + 1), 3.0))
                    continue
                raise LLMProviderError(
                    f"Unable to connect to {self.provider_name} API ({type(exc).__name__})."
                ) from exc

        raise LLMProviderError(
            f"{self.provider_name} request failed: {last_exc}"
        )


class GroqGenerator(_BaseOpenAICompatibleGenerator):
    """Primary free-tier hosted LLM generator using Groq's OpenAI-compatible API."""

    provider_name = "Groq"

    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        max_retries: Optional[int] = None,
        max_retry_wait_seconds: Optional[float] = None,
        max_completion_tokens: Optional[int] = None,
        reasoning_effort: Optional[str] = None,
    ):
        resolved_key = (
            api_key
            if api_key is not None
            else (os.getenv("GROQ_API_KEY") or settings.GROQ_API_KEY)
        )
        resolved_base = (
            base_url
            if base_url is not None
            else (os.getenv("GROQ_BASE_URL") or settings.GROQ_BASE_URL)
        )
        resolved_model = model or os.getenv("LLM_MODEL") or settings.LLM_MODEL
        self.reasoning_effort = (
            reasoning_effort
            if reasoning_effort is not None
            else (os.getenv("LLM_REASONING_EFFORT") or settings.LLM_REASONING_EFFORT)
        )
        super().__init__(
            api_key=resolved_key,
            env_var_name="GROQ_API_KEY",
            base_url=resolved_base,
            model=resolved_model,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            max_retry_wait_seconds=max_retry_wait_seconds,
            max_completion_tokens=max_completion_tokens,
        )

    def _build_payload(self, prompt: str) -> Dict[str, Any]:
        payload = super()._build_payload(prompt)
        # Groq uses max_completion_tokens for Chat Completions
        payload.pop("max_tokens", None)
        payload["max_completion_tokens"] = self.max_completion_tokens
        effort = (self.reasoning_effort or "").strip().lower()
        model_lower = self.model.lower()
        if effort and ("gpt-oss" in model_lower or "qwen3" in model_lower):
            if "gpt-oss" in model_lower and effort not in ("low", "medium", "high"):
                effort = "low"
            payload["reasoning_effort"] = effort
        return payload


class OpenRouterGenerator(_BaseOpenAICompatibleGenerator):
    """Rollback generator using OpenRouter's OpenAI-compatible Chat Completions API."""

    provider_name = "OpenRouter"

    def __init__(
        self,
        model: str = "openai/gpt-4o-mini",
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        max_retries: Optional[int] = None,
        max_retry_wait_seconds: Optional[float] = None,
        max_completion_tokens: Optional[int] = None,
    ):
        resolved_key = (
            api_key
            if api_key is not None
            else (os.getenv("OPENROUTER_API_KEY") or settings.OPENROUTER_API_KEY)
        )
        resolved_base = (
            base_url
            if base_url is not None
            else (os.getenv("OPENROUTER_BASE_URL") or settings.OPENROUTER_BASE_URL)
        )
        super().__init__(
            api_key=resolved_key,
            env_var_name="OPENROUTER_API_KEY",
            base_url=resolved_base,
            model=model,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            max_retry_wait_seconds=max_retry_wait_seconds,
            max_completion_tokens=max_completion_tokens,
        )


def create_llm_generator(
    provider: Optional[str] = None,
    model: Optional[str] = None,
) -> _BaseOpenAICompatibleGenerator:
    """
    Instantiate the explicitly configured LLM generator without silently
    falling back between providers.
    """
    active_provider = (
        (provider or os.getenv("LLM_PROVIDER") or settings.LLM_PROVIDER or "groq")
        .strip()
        .lower()
    )
    active_model = (model or os.getenv("LLM_MODEL") or settings.LLM_MODEL).strip()

    if active_provider == "groq":
        return GroqGenerator(model=active_model)
    if active_provider == "openrouter":
        return OpenRouterGenerator(model=active_model)

    raise LLMConfigurationError(
        f"Unsupported LLM_PROVIDER '{active_provider}'. Expected 'groq' or 'openrouter'."
    )
