import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TenantMixin, TimestampMixin, utcnow


def _enum(e: type[Enum], length: int = 20) -> SAEnum:
    return SAEnum(e, native_enum=False, length=length, values_callable=lambda x: [m.value for m in x])


class Channel(str, Enum):
    PHONE = "phone"
    EMAIL = "email"
    CHAT = "chat"


class SpeakerRole(str, Enum):
    AGENT = "agent"
    CUSTOMER = "customer"
    SYSTEM = "system"


class SourceFormat(str, Enum):
    JSON = "json"
    CSV = "csv"
    TXT = "txt"
    SEED = "seed"


class ImportBatch(IdMixin, TenantMixin, Base):
    """One uploaded file. Keeps a per-file summary so failed rows are explainable."""

    __tablename__ = "import_batches"

    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    filename: Mapped[str] = mapped_column(String(255))
    source_format: Mapped[SourceFormat] = mapped_column(_enum(SourceFormat))
    total: Mapped[int] = mapped_column(Integer, default=0)
    imported: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    # [{"index": 3, "external_id": "...", "error": "..."}] and non-fatal warnings
    errors: Mapped[list] = mapped_column(JSON, default=list)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Conversation(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "conversations"
    __table_args__ = (
        # Same transcript uploaded twice in one org is skipped, not duplicated.
        UniqueConstraint("org_id", "content_hash", name="uq_conversations_org_hash"),
        UniqueConstraint("org_id", "external_id", name="uq_conversations_org_external_id"),
    )

    external_id: Mapped[str | None] = mapped_column(String(120))
    channel: Mapped[Channel] = mapped_column(_enum(Channel), index=True)
    subject: Mapped[str | None] = mapped_column(String(300))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    # Linked only to a support agent of the SAME org; otherwise null + agent_ref keeps the raw value.
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    agent_ref: Mapped[str | None] = mapped_column(String(255))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_format: Mapped[SourceFormat] = mapped_column(_enum(SourceFormat))
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("import_batches.id", ondelete="SET NULL"), index=True
    )
    content_hash: Mapped[str] = mapped_column(String(64))
    message_count: Mapped[int] = mapped_column(Integer, default=0)
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)

    agent: Mapped["User | None"] = relationship(foreign_keys=[agent_id])  # noqa: F821
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", order_by="Message.seq", cascade="all, delete-orphan"
    )


class Message(IdMixin, TenantMixin, Base):
    """org_id is duplicated from the conversation on purpose: every tenant table filters on its own column."""

    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("conversation_id", "seq", name="uq_messages_conversation_seq"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)  # 0-based order; evaluations cite messages by seq
    speaker_role: Mapped[SpeakerRole] = mapped_column(_enum(SpeakerRole))
    speaker_name: Mapped[str | None] = mapped_column(String(200))
    timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    text: Mapped[str] = mapped_column(Text)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
