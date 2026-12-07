"""Evaluation configs, jobs, executions (observability) and evaluation results.

    EvaluationConfig  = model + published prompt version + published criteria version + retrieval settings
    EvaluationJob     = one unit of background work (queue state lives here, in Postgres)
    EvaluationExecution = one attempt at a job: per-stage timings, tokens, cost, errors (observability)
    Evaluation        = the result: per-criterion scores, claim verdicts, evidence snapshot, final score
"""
import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
                        Uuid, text)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TenantMixin, TimestampMixin, utcnow


def _enum(e: type[Enum], length: int = 20) -> SAEnum:
    return SAEnum(e, native_enum=False, length=length, values_callable=lambda x: [m.value for m in x])


class ConfigStatus(str, Enum):
    CANDIDATE = "candidate"
    ACTIVE = "active"        # the one config used for production evaluations (max one per org)
    RETIRED = "retired"


class Purpose(str, Enum):
    PRODUCTION = "production"   # counts in dashboards and analytics
    PLAYGROUND = "playground"   # model comparison; never mixed with production numbers
    REGRESSION = "regression"   # reference-dataset runs; never mixed with production numbers


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE_JOB_STATUSES = (JobStatus.QUEUED.value, JobStatus.RUNNING.value)


class ReviewStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    CORRECTED = "corrected"
    REJECTED = "rejected"


class EvaluationConfig(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "evaluation_configs"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_eval_configs_org_name"),)

    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(30))          # "gemini" | "mock"
    model: Mapped[str] = mapped_column(String(100))
    prompt_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("prompt_versions.id"), index=True)
    criteria_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("criteria_set_versions.id"), index=True)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)  # retrieval + generation settings
    pricing: Mapped[dict] = mapped_column(JSON, default=dict)   # {"input_per_1m": .., "output_per_1m": ..} USD
    status: Mapped[ConfigStatus] = mapped_column(_enum(ConfigStatus), default=ConfigStatus.CANDIDATE, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class EvaluationBatch(IdMixin, TenantMixin, Base):
    __tablename__ = "evaluation_batches"

    name: Mapped[str] = mapped_column(String(200))
    config_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("evaluation_configs.id"))
    purpose: Mapped[Purpose] = mapped_column(_enum(Purpose), default=Purpose.PRODUCTION)
    total: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)    # already evaluated / already queued
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class EvaluationJob(IdMixin, TenantMixin, Base):
    __tablename__ = "evaluation_jobs"
    __table_args__ = (
        # Duplicate-processing prevention: at most ONE queued/running job per (conversation, config, purpose).
        Index("uq_eval_jobs_active_key", "idempotency_key", unique=True,
              postgresql_where=text("status IN ('queued', 'running')"),
              sqlite_where=text("status IN ('queued', 'running')")),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("conversations.id", ondelete="CASCADE"),
                                                       index=True)
    config_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("evaluation_configs.id"), index=True)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("evaluation_batches.id", ondelete="SET NULL"),
                                                       index=True)
    purpose: Mapped[Purpose] = mapped_column(_enum(Purpose), default=Purpose.PRODUCTION)
    # playground run id / regression run id this job belongs to (null for production)
    scope_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[JobStatus] = mapped_column(_enum(JobStatus), default=JobStatus.QUEUED, index=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    last_error: Mapped[str | None] = mapped_column(Text)
    evaluation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvaluationExecution(IdMixin, TenantMixin, Base):
    """One attempt to run a job. This is the observability record: the 'execution id'."""

    __tablename__ = "evaluation_executions"

    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("evaluation_jobs.id", ondelete="CASCADE"), index=True)
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))   # running | succeeded | failed
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(100))
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    criteria_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    stages: Mapped[list] = mapped_column(JSON, default=list)      # [{name, status, duration_ms, detail}]
    llm_calls: Mapped[list] = mapped_column(JSON, default=list)   # [{kind, tokens_in, tokens_out, latency_ms, error}]
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    error_type: Mapped[str | None] = mapped_column(String(60))
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Evaluation(IdMixin, TenantMixin, Base):
    __tablename__ = "evaluations"

    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("conversations.id", ondelete="CASCADE"),
                                                       index=True)
    config_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("evaluation_configs.id"), index=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("evaluation_jobs.id", ondelete="SET NULL"))
    execution_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("evaluation_executions.id",
                                                                             ondelete="SET NULL"))
    purpose: Mapped[Purpose] = mapped_column(_enum(Purpose), default=Purpose.PRODUCTION, index=True)
    # exact versions used: any historical score can be explained with the rules that produced it
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(100))
    prompt_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("prompt_versions.id"))
    criteria_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("criteria_set_versions.id"))

    overall_score: Mapped[float] = mapped_column(Float, index=True)   # 0-100, computed in code
    passed: Mapped[bool] = mapped_column(Boolean, index=True)
    mandatory_failed: Mapped[list] = mapped_column(JSON, default=list)  # criterion keys
    criterion_results: Mapped[list] = mapped_column(JSON, default=list)
    claims: Mapped[list] = mapped_column(JSON, default=list)
    evidence: Mapped[list] = mapped_column(JSON, default=list)          # snapshot of C1..Cn as sent to the model
    adjustments: Mapped[list] = mapped_column(JSON, default=list)       # guardrail corrections made by code
    summary: Mapped[str | None] = mapped_column(Text)
    policy_violation_count: Mapped[int] = mapped_column(Integer, default=0)
    injection_detected: Mapped[bool] = mapped_column(Boolean, default=False)
    injection_flags: Mapped[list] = mapped_column(JSON, default=list)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    review_status: Mapped[ReviewStatus] = mapped_column(_enum(ReviewStatus), default=ReviewStatus.PENDING, index=True)

    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    config: Mapped[EvaluationConfig] = relationship()
