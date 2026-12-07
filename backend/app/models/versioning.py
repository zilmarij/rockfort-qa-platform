"""Criteria sets and prompt templates, each with numbered, immutable versions.

Lifecycle of a version:  draft --publish--> published   (published content can never change)
Historical evaluations store the exact version ids they used, so any past score can be
explained with the rules and prompt that produced it.
"""
import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid, event
from sqlalchemy import Enum as SAEnum
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.db.base import Base, IdMixin, TenantMixin, TimestampMixin, utcnow


class VersionStatus(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"


def _status_col():
    return mapped_column(SAEnum(VersionStatus, native_enum=False, length=20,
                                values_callable=lambda x: [m.value for m in x]), default=VersionStatus.DRAFT)


class CriteriaSet(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "criteria_sets"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_criteria_sets_org_name"),)

    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    versions: Mapped[list["CriteriaSetVersion"]] = relationship(
        back_populates="criteria_set", order_by="CriteriaSetVersion.version", cascade="all, delete-orphan")


class CriteriaSetVersion(IdMixin, TenantMixin, Base):
    __tablename__ = "criteria_set_versions"
    __table_args__ = (UniqueConstraint("criteria_set_id", "version", name="uq_criteria_versions_set_version"),)
    IMMUTABLE_FIELDS = ("criteria", "pass_threshold", "version")

    criteria_set_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("criteria_sets.id", ondelete="CASCADE"),
                                                       index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[VersionStatus] = _status_col()
    criteria: Mapped[list] = mapped_column(JSON)          # list[CriterionDef] snapshot (see schemas/versioning.py)
    pass_threshold: Mapped[float] = mapped_column(Float)  # overall weighted score (0-100) needed to pass
    change_note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    criteria_set: Mapped[CriteriaSet] = relationship(back_populates="versions")


class PromptTemplate(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "prompt_templates"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_prompt_templates_org_name"),)

    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    versions: Mapped[list["PromptVersion"]] = relationship(
        back_populates="template", order_by="PromptVersion.version", cascade="all, delete-orphan")


class PromptVersion(IdMixin, TenantMixin, Base):
    __tablename__ = "prompt_versions"
    __table_args__ = (UniqueConstraint("template_id", "version", name="uq_prompt_versions_template_version"),)
    IMMUTABLE_FIELDS = ("system_prompt", "user_template", "version")

    template_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("prompt_templates.id", ondelete="CASCADE"),
                                                   index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[VersionStatus] = _status_col()
    system_prompt: Mapped[str] = mapped_column(Text)
    user_template: Mapped[str] = mapped_column(Text)  # must contain {{criteria}}, {{evidence}}, {{transcript}}
    change_note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    template: Mapped[PromptTemplate] = relationship(back_populates="versions")


class ImmutableVersionError(RuntimeError):
    pass


@event.listens_for(Session, "before_flush")
def _guard_published_versions(session: Session, _ctx, _instances) -> None:
    """Last line of defence: even code that bypasses the API cannot edit or delete a published version."""
    for obj in list(session.dirty) + list(session.deleted):
        if not isinstance(obj, (CriteriaSetVersion, PromptVersion)):
            continue
        state = sa_inspect(obj)
        status_hist = state.attrs.status.history
        was_published = (status_hist.deleted and status_hist.deleted[0] == VersionStatus.PUBLISHED) or (
            not status_hist.deleted and obj.status == VersionStatus.PUBLISHED and not status_hist.added)
        if not was_published:
            continue
        if obj in session.deleted:
            raise ImmutableVersionError("published versions cannot be deleted")
        changed = [f for f in obj.IMMUTABLE_FIELDS if state.attrs[f].history.has_changes()]
        if changed or status_hist.has_changes():
            raise ImmutableVersionError(f"published versions are immutable (tried to change: "
                                        f"{', '.join(changed) or 'status'})")
