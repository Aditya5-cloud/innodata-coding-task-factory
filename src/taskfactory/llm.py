"""Pluggable zero-budget LLM provider abstraction and structured JSON parsing."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

# Prevent litellm from blocking startup for ~45s trying to fetch remote pricing JSON offline.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import litellm
from pydantic import BaseModel, ValidationError

litellm.telemetry = False
litellm.suppress_debug_info = True
litellm.drop_params = True

from taskfactory.config import FactoryConfig

ModelT = TypeVar("ModelT", bound=BaseModel)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class LLMUsageRecord:
    """Audit record for a single LLM completion call (contains zero secrets)."""

    provider: str
    model: str
    purpose: str
    duration_sec: float
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass(frozen=True)
class LLMResponse:
    """Text response returned by a ModelProvider."""

    text: str
    usage: LLMUsageRecord


class ModelProvider(Protocol):
    """Protocol implemented by live LiteLLM providers and deterministic test mocks."""

    @property
    def model_name(self) -> str:
        """Human-readable identifier of the configured model."""

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        purpose: str,
        temperature: float = 0.2,
    ) -> LLMResponse:
        """Generate a completion from system and user prompts."""


class LLMConfigurationError(RuntimeError):
    """Raised when no valid free-tier API key or Ollama endpoint is configured."""


class LiteLLMProvider:
    """Zero-budget provider supporting Gemini free tier, Groq, OpenAI-compatible, or Ollama."""

    def __init__(self, config: FactoryConfig, *, api_key: str | None = None):
        self.config = config
        self._provider = config.llm_provider.strip().lower()
        self._model = self._resolve_model_name()
        self._api_key = api_key.strip() if api_key and api_key.strip() else None

    @property
    def model_name(self) -> str:
        return self._model

    def _resolve_model_name(self) -> str:
        if self._provider == "ollama":
            return self.config.ollama_model
        return self.config.llm_model

    def validate_credentials_present(self) -> None:
        """Fail early with beginner-friendly instructions if required env vars are missing."""
        if self._provider == "ollama" or self._api_key:
            return
        if self._provider == "gemini" and not os.environ.get("GEMINI_API_KEY", "").strip():
            raise LLMConfigurationError(
                "GEMINI_API_KEY is not set. Add your free Google AI Studio key to .env "
                "or set TASKFACTORY_LLM_PROVIDER=ollama."
            )
        if self._provider == "groq" and not os.environ.get("GROQ_API_KEY", "").strip():
            raise LLMConfigurationError(
                "GROQ_API_KEY is not set. Add your free Groq API key to .env "
                "or set TASKFACTORY_LLM_PROVIDER=ollama."
            )
        if self._provider == "openai_compatible" and not os.environ.get("OPENAI_API_KEY", "").strip():
            raise LLMConfigurationError(
                "OPENAI_API_KEY is not set for openai_compatible provider."
            )

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        purpose: str,
        temperature: float = 0.2,
    ) -> LLMResponse:
        self.validate_credentials_present()
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "timeout": 120,
        }
        if self._api_key:
            kwargs["api_key"] = self._api_key
        if self._provider == "ollama":
            kwargs["api_base"] = self.config.ollama_host
        elif self._provider == "openai_compatible":
            base_url = os.environ.get("OPENAI_BASE_URL", "").strip()
            if base_url:
                kwargs["api_base"] = base_url

        started = time.perf_counter()
        response = None
        last_exc: Exception | None = None
        active_model = self._model
        for retry_idx in range(4):
            kwargs["model"] = active_model
            try:
                response = litellm.completion(**kwargs)
                break
            except Exception as exc:
                last_exc = exc
                msg = str(exc).lower()
                if (
                    self._provider == "gemini"
                    and ("no longer available" in msg or "404" in msg or "not_found" in msg)
                    and active_model != "gemini/gemini-3.5-flash-lite"
                ):
                    active_model = "gemini/gemini-3.5-flash-lite"
                    self._model = active_model
                    continue
                is_transient = any(
                    token in msg
                    for token in (
                        "rate limit",
                        "429",
                        "503",
                        "unavailable",
                        "high demand",
                        "overloaded",
                        "resource_exhausted",
                        "temporarily",
                        "timeout",
                    )
                )
                if not is_transient or retry_idx == 3:
                    raise self._sanitize_exception(exc) from None
                time.sleep(4 * (retry_idx + 1))

        if response is None and last_exc is not None:
            raise self._sanitize_exception(last_exc)
        duration = round(time.perf_counter() - started, 3)

        content = response.choices[0].message.content or ""
        usage_obj = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage_obj, "completion_tokens", 0) or 0)

        return LLMResponse(
            text=content,
            usage=LLMUsageRecord(
                provider=self._provider,
                model=active_model,
                purpose=purpose,
                duration_sec=duration,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            ),
        )

    def _sanitize_exception(self, exc: Exception) -> RuntimeError:
        """Strip any API key substrings from provider exceptions before surfacing."""
        msg = str(exc)
        for secret in (
            self._api_key,
            os.environ.get("GEMINI_API_KEY"),
            os.environ.get("GROQ_API_KEY"),
            os.environ.get("OPENAI_API_KEY"),
        ):
            if secret and secret.strip():
                msg = msg.replace(secret.strip(), "[REDACTED]")
        return RuntimeError(f"{type(exc).__name__}: {msg}")


@dataclass
class MockModelProvider:
    """Deterministic scripted provider used in offline tests without API calls."""

    responses: list[str]
    model_label: str = "mock/deterministic-test-model"
    calls: list[dict[str, str]] = field(default_factory=list)
    _cursor: int = 0

    @property
    def model_name(self) -> str:
        return self.model_label

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        purpose: str,
        temperature: float = 0.2,
    ) -> LLMResponse:
        self.calls.append(
            {
                "purpose": purpose,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
            }
        )
        if self._cursor >= len(self.responses):
            raise IndexError(
                f"MockModelProvider exhausted after {len(self.responses)} responses "
                f"(requested call for {purpose!r})."
            )
        text = self.responses[self._cursor]
        self._cursor += 1
        return LLMResponse(
            text=text,
            usage=LLMUsageRecord(
                provider="mock",
                model=self.model_label,
                purpose=purpose,
                duration_sec=0.01,
            ),
        )


def extract_json_payload(raw_text: str) -> Any:
    """Parse JSON from raw model text, stripping markdown code fences if present."""
    stripped = raw_text.strip()
    fence_match = _JSON_FENCE_RE.search(stripped)
    candidate = fence_match.group(1).strip() if fence_match else stripped
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        # Fallback: locate outermost JSON object or array boundaries.
        obj_start = candidate.find("{")
        arr_start = candidate.find("[")
        starts = [idx for idx in (obj_start, arr_start) if idx != -1]
        if not starts:
            raise
        start = min(starts)
        end_char = "}" if candidate[start] == "{" else "]"
        end = candidate.rfind(end_char)
        if end <= start:
            raise
        return json.loads(candidate[start : end + 1])


def generate_structured_model(
    provider: ModelProvider,
    schema_cls: type[ModelT],
    *,
    system_prompt: str,
    user_prompt: str,
    purpose: str,
    max_retries: int = 2,
    temperature: float = 0.2,
) -> tuple[ModelT, list[LLMUsageRecord]]:
    """Invoke provider and validate output against a Pydantic schema with retry on format errors."""
    usages: list[LLMUsageRecord] = []
    current_prompt = user_prompt
    last_error = ""

    for attempt in range(max_retries + 1):
        prompt = current_prompt
        if attempt > 0:
            prompt = (
                f"{user_prompt}\n\n"
                f"PREVIOUS OUTPUT FAILED VALIDATION:\n{last_error}\n"
                "Return ONLY valid JSON matching the requested schema."
            )
        resp = provider.generate(
            system_prompt=system_prompt,
            user_prompt=prompt,
            purpose=f"{purpose}#try{attempt + 1}",
            temperature=temperature,
        )
        usages.append(resp.usage)
        try:
            parsed_raw = extract_json_payload(resp.text)
            return schema_cls.model_validate(parsed_raw), usages
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            last_error = str(exc)

    raise ValueError(
        f"Failed to obtain valid {schema_cls.__name__} for {purpose}: {last_error}"
    )
