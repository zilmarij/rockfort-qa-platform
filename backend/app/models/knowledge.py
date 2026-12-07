import uuid
from enum import Enum

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TenantMixin, TimestampMixin


def _enum(e: type[Enum], length: int = 30) -> SAEnum:
    return SAEnum(e, native_enum=False, length=length, values_callable=lambda x: [m.value for m in x])


class DocType(str, Enum):
    POLICY = "policy"
    FAQ = "faq"
    PRODUCT_DOC = "product_doc"
    REFUND_GUIDELINE = "refund_guideline"
    OTHER = "other"


class DocStatus(str, Enum):
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class KnowledgeDocument(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = (UniqueConstraint("org_id", "content_hash", name="uq_kdocs_org_hash"),)

    title: Mapped[str] = mapped_column(String(300))
    doc_type: Mapped[DocType] = mapped_column(_enum(DocType), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    file_format: Mapped[str] = mapped_column(String(10))
    content_hash: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)  # full extracted text, so the index can always be rebuilt
    status: Mapped[DocStatus] = mapped_column(_enum(DocStatus, 20), default=DocStatus.PROCESSING)
    error: Mapped[str | None] = mapped_column(Text)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    embedding_model: Mapped[str | None] = mapped_column(String(100))
    # Inactive docs are removed from search but kept so old evaluations' citations still resolve.
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))

    chunks: Mapped[list["KnowledgeChunk"]] = relationship(
        back_populates="document", order_by="KnowledgeChunk.seq", cascade="all, delete-orphan"
    )


class KnowledgeChunk(IdMixin, TenantMixin, Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (UniqueConstraint("document_id", "seq", name="uq_kchunks_doc_seq"),)

    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(500))
    text: Mapped[str] = mapped_column(Text)

    document: Mapped[KnowledgeDocument] = relationship(back_populates="chunks")
