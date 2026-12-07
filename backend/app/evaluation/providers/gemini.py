"""Gemini generation with enforced JSON output.

Timeouts, rate limits (429) and 5xx are retried inside the call with exponential backoff.
What still fails after that is raised as AIProviderError(retryable=...) so the job layer can
decide whether to retry the whole job later.
"""
import time

from pydantic import BaseModel

from app.ai.retry import RETRYABLE_STATUS, AIProviderError, is_daily_quota, with_retries
from app.evaluation.providers.base import LLMResult, MockContext


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout_s: float, max_retries: int, thinking_level: str | None = None):
        from google import genai
        from google.genai import types

        self._types = types
        self._client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout_s * 1000)))
        self.model = model
        self.max_retries = max_retries
        self.thinking_level = (thinking_level or "").upper() or None

    def generate(self, system: str, user: str, response_model: type[BaseModel],
                 context: MockContext | None = None) -> LLMResult:
        from google.genai import errors

        def make_config(with_thinking: bool):
            extra = {}
            if with_thinking and self.thinking_level:
                # Low thinking: the task is comparing text against rules, not deep reasoning. Much faster.
                extra["thinking_config"] = self._types.ThinkingConfig(thinking_level=self.thinking_level)
            return self._types.GenerateContentConfig(
                system_instruction=system, temperature=0.0, response_mime_type="application/json",
                response_schema=response_model, **extra)

        state = {"thinking": True}

        def call() -> LLMResult:
            start = time.perf_counter()
            try:
                try:
                    resp = self._client.models.generate_content(model=self.model, contents=user,
                                                                config=make_config(state["thinking"]))
                except errors.ClientError as e:
                    # Some models reject thinking settings: fall back once without them.
                    if state["thinking"] and self.thinking_level and "think" in str(e.message).lower():
                        state["thinking"] = False
                        resp = self._client.models.generate_content(model=self.model, contents=user,
                                                                    config=make_config(False))
                    else:
                        raise
            except errors.APIError as e:
                if is_daily_quota(e.code, str(e.message)):
                    raise AIProviderError(f"Gemini daily quota exhausted for {self.model}: {e.message}",
                                          retryable=False, status=e.code, kind="quota_exhausted") from e
                raise AIProviderError(f"Gemini error {e.code}: {e.message}",
                                      retryable=e.code in RETRYABLE_STATUS, status=e.code) from e
            except Exception as e:  # network error / timeout
                raise AIProviderError(f"Gemini request failed: {type(e).__name__}: {e}", retryable=True) from e
            usage = resp.usage_metadata
            tokens_out = (getattr(usage, "candidates_token_count", 0) or 0) + \
                         (getattr(usage, "thoughts_token_count", 0) or 0)  # thinking tokens are billed as output
            return LLMResult(text=resp.text or "", tokens_in=getattr(usage, "prompt_token_count", 0) or 0,
                             tokens_out=tokens_out, latency_ms=int((time.perf_counter() - start) * 1000),
                             model=self.model)

        return with_retries(call, max_retries=self.max_retries)
