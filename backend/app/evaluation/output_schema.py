"""The JSON shape the model must return. Sent to Gemini as the response schema and
re-validated by us afterwards (providers can still return bad data)."""
from typing import Literal

from pydantic import BaseModel, Field

Verdict = Literal["verified", "unsupported", "contradicted", "policy_violation", "insufficient_evidence"]
VERDICTS = ("verified", "unsupported", "contradicted", "policy_violation", "insufficient_evidence")


class CriterionJudgment(BaseModel):
    key: str
    score: int = Field(ge=1, le=5)
    explanation: str = Field(min_length=1, max_length=2000)
    message_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class ClaimJudgment(BaseModel):
    message_id: str
    claim: str = Field(min_length=1, max_length=1000)
    verdict: Verdict
    evidence_ids: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1, max_length=2000)


class EvaluationOutput(BaseModel):
    criteria: list[CriterionJudgment]
    claims: list[ClaimJudgment] = Field(default_factory=list)
    injection_detected: bool = False
    injection_message_ids: list[str] = Field(default_factory=list)
    summary: str = Field(default="", max_length=3000)
