from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel


@dataclass
class LLMResult:
    text: str
    tokens_in: int
    tokens_out: int
    latency_ms: int
    model: str


@dataclass
class MockContext:
    """Structured view of the same inputs the prompt contains. Only the mock provider reads it,
    so it can behave like an evaluator without parsing prompt text. Real providers ignore it."""
    org_name: str
    channel: str
    messages: list[dict] = field(default_factory=list)   # {"id": "M0", "role": "agent", "text": ...}
    evidence: list[dict] = field(default_factory=list)   # {"id": "C1", "title": ..., "section": ..., "text": ...}
    criteria: list[dict] = field(default_factory=list)   # applicable CriterionDef dicts
    repair: bool = False                                  # True on the second (repair) call


class LLMProvider(Protocol):
    name: str
    model: str

    def generate(self, system: str, user: str, response_model: type[BaseModel],
                 context: MockContext | None = None) -> LLMResult: ...


def get_provider(provider: str, model: str, settings: dict | None = None) -> LLMProvider:
    if provider == "mock":
        from app.evaluation.providers.mock import MockProvider
        return MockProvider(model)
    if provider == "gemini":
        from app.core.config import get_settings
        from app.evaluation.providers.gemini import GeminiProvider
        s = get_settings()
        if not s.gemini_api_key:
            from app.ai.retry import AIProviderError
            raise AIProviderError("GEMINI_API_KEY is not set", retryable=False)
        return GeminiProvider(s.gemini_api_key, model, s.ai_generation_timeout_s, s.ai_generation_max_retries,
                              thinking_level=(settings or {}).get("thinking_level") or s.eval_thinking_level)
    raise ValueError(f"unknown provider '{provider}'")
