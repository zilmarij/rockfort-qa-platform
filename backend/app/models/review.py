import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, String, Text, Uuid
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TenantMixin, utcnow
from app.models.evaluation import ReviewStatus


class EvaluationReview(IdMixin, TenantMixin, Base):
    """A human's verdict on one AI evaluation. The evaluation row is never modified (apart from its
    review_status pointer), so the AI result and every human review sit side by side forever.
    A conversation can be reviewed again; the newest review is `is_current`."""

    __tablename__ = "evaluation_reviews"

    evaluation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("evaluations.id", ondelete="CASCADE"),
                                                     index=True)
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"),
                                                          index=True)
    decision: Mapped[ReviewStatus] = mapped_column(SAEnum(ReviewStatus, native_enum=False, length=20,
                                                          values_callable=lambda x: [m.value for m in x]))
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    criterion_overrides: Mapped[list] = mapped_column(JSON, default=list)   # [{key, ai_score, human_score, reason}]
    claim_decisions: Mapped[list] = mapped_column(JSON, default=list)       # [{index, decision, ai_verdict, ...}]
    feedback: Mapped[str | None] = mapped_column(Text)
    # Human result, re-calculated by the same deterministic scoring code (null when rejected)
    human_overall_score: Mapped[float | None] = mapped_column(Float)
    human_passed: Mapped[bool | None] = mapped_column(Boolean)
    human_mandatory_failed: Mapped[list] = mapped_column(JSON, default=list)
    human_criterion_results: Mapped[list] = mapped_column(JSON, default=list)
    human_claims: Mapped[list] = mapped_column(JSON, default=list)
    ai_model: Mapped[str] = mapped_column(String(100))   # copied for agreement analytics per model
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
