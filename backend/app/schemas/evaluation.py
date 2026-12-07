import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.conversation import Channel
from app.models.evaluation import ConfigStatus, JobStatus, Purpose, ReviewStatus


class ConfigSettings(BaseModel):
    max_evidence_chunks: int = Field(default=12, ge=1, le=30)
    per_query_k: int = Field(default=3, ge=1, le=10)
    cosine_floor: float | None = Field(default=None, ge=0, le=1, description="Default depends on embedding model")
    query_mode: Literal["exchange"] = "exchange"   # "claims" (LLM claim extraction) is a planned option
    fallback_model: str | None = Field(
        default=None, max_length=100,
        description="Same-provider backup model used when the primary is overloaded, rate limited or timing out")
    thinking_level: Literal["minimal", "low", "medium", "high"] | None = Field(
        default=None, description="Gemini thinking level; default from EVAL_THINKING_LEVEL (low)")


class Pricing(BaseModel):
    input_per_1m: float = Field(default=0, ge=0, description="USD per 1M input tokens")
    output_per_1m: float = Field(default=0, ge=0, description="USD per 1M output tokens")


class EvaluationConfigCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    provider: Literal["gemini", "mock"]
    model: str = Field(min_length=2, max_length=100)
    prompt_version_id: uuid.UUID
    criteria_version_id: uuid.UUID
    settings: ConfigSettings = Field(default_factory=ConfigSettings)
    pricing: Pricing = Field(default_factory=Pricing)


class EvaluationConfigOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    provider: str
    model: str
    prompt_version_id: uuid.UUID
    criteria_version_id: uuid.UUID
    settings: dict
    pricing: dict
    status: ConfigStatus
    created_at: datetime


class EvaluateRequest(BaseModel):
    conversation_id: uuid.UUID
    config_id: uuid.UUID | None = Field(default=None, description="Default: the organization's active config")
    force: bool = Field(default=False, description="Re-evaluate even if already evaluated with this config")


class BatchFilters(BaseModel):
    channel: Channel | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    limit: int = Field(default=100, ge=1, le=1000)


class BatchRequest(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    config_id: uuid.UUID | None = None
    conversation_ids: list[uuid.UUID] | None = Field(default=None, max_length=1000)
    filters: BatchFilters | None = None
    force: bool = False


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    config_id: uuid.UUID
    batch_id: uuid.UUID | None
    purpose: Purpose
    status: JobStatus
    cancel_requested: bool
    attempts: int
    max_attempts: int
    last_error: str | None
    evaluation_id: uuid.UUID | None
    created_at: datetime
    next_run_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None


class EnqueueResponse(BaseModel):
    jobs: list[JobOut]
    skipped: list[dict]
    batch_id: uuid.UUID | None = None


class BatchOut(BaseModel):
    id: uuid.UUID
    name: str
    config_id: uuid.UUID
    total: int
    skipped: int
    created_at: datetime
    by_status: dict[str, int]
    done: bool


class EvaluationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    config_id: uuid.UUID
    purpose: Purpose
    provider: str
    model: str
    overall_score: float
    passed: bool
    mandatory_failed: list[str]
    policy_violation_count: int
    injection_detected: bool
    needs_review: bool
    review_status: ReviewStatus
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: int
    created_at: datetime


class EvaluationDetail(EvaluationSummary):
    job_id: uuid.UUID | None
    execution_id: uuid.UUID | None
    prompt_version_id: uuid.UUID
    criteria_version_id: uuid.UUID
    criterion_results: list[dict]
    claims: list[dict]
    evidence: list[dict]
    adjustments: list[dict]
    injection_flags: list[dict]
    summary: str | None
    messages: list[dict] = Field(default_factory=list, description="Transcript, so M# citations resolve")
    current_review: dict | None = Field(default=None, description="Latest human review (AI result stays as is)")


class EvaluationPage(BaseModel):
    items: list[EvaluationSummary]
    total: int
    limit: int
    offset: int


class ExecutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_id: uuid.UUID
    attempt: int
    status: str
    provider: str
    model: str
    prompt_version_id: uuid.UUID | None
    criteria_version_id: uuid.UUID | None
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: int
    error_type: str | None
    error_message: str | None
    started_at: datetime
    finished_at: datetime | None


class ExecutionDetail(ExecutionOut):
    stages: list[dict]
    llm_calls: list[dict]
