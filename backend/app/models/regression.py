"""Model comparison playground, reference datasets and regression runs.

Reference datasets are "answer keys": conversations with expected results written in advance
(manually, or copied from a human review). Runs on them use purpose=regression, so they never
mix with production numbers.
"""
import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TenantMixin, TimestampMixin, utcnow

DEFAULT_THRESHOLDS = {
    "min_accuracy": 0.85,             # pass/fail matches expected
    "min_violation_recall": 0.90,     # share of real violations the config catches
    "min_violation_precision": 0.75,  # share of flagged violations that are real
    "max_score_mae": 0.75,            # average criterion score gap (1-5 scale)
    "max_failure_rate": 0.10,         # evaluations that errored
}


class PlaygroundRun(IdMixin, TenantMixin, Base):
    __tablename__ = "playground_runs"

    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("conversations.id", ondelete="CASCADE"))
    config_ids: Mapped[list] = mapped_column(JSON)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ReferenceDataset(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "reference_datasets"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_reference_datasets_org_name"),)

    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    is_gate: Mapped[bool] = mapped_column(Boolean, default=False)   # the dataset promotions are checked against
    thresholds: Mapped[dict] = mapped_column(JSON, default=lambda: dict(DEFAULT_THRESHOLDS))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class DatasetItem(IdMixin, TenantMixin, Base):
    __tablename__ = "dataset_items"
    __table_args__ = (UniqueConstraint("dataset_id", "conversation_id", name="uq_dataset_items_conversation"),)

    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("reference_datasets.id", ondelete="CASCADE"),
                                                  index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("conversations.id", ondelete="CASCADE"))
    label: Mapped[str | None] = mapped_column(String(200))            # e.g. "S07 unauthorised discount"
    expected_passed: Mapped[bool | None] = mapped_column(Boolean)
    expected_violation: Mapped[bool | None] = mapped_column(Boolean)  # None = derived from expected_findings
    expected_scores: Mapped[dict] = mapped_column(JSON, default=dict)      # {criterion_key: 1-5}
    expected_findings: Mapped[list] = mapped_column(JSON, default=list)    # [{verdict, claim_contains?, message_id?}]
    expected_evidence: Mapped[list] = mapped_column(JSON, default=list)    # section texts that should be cited
    notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20), default="manual")      # manual | from_review
    source_evaluation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RegressionRun(IdMixin, TenantMixin, Base):
    __tablename__ = "regression_runs"

    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("reference_datasets.id", ondelete="CASCADE"),
                                                  index=True)
    config_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("evaluation_configs.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="running")   # running | completed
    total: Mapped[int] = mapped_column(Integer, default=0)
    auto_promote: Mapped[bool] = mapped_column(Boolean, default=False)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    gate: Mapped[dict] = mapped_column(JSON, default=dict)          # {passed, checks:[...]}
    item_results: Mapped[list] = mapped_column(JSON, default=list)
    promotion: Mapped[dict] = mapped_column(JSON, default=dict)     # what happened with auto_promote
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
