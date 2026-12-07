import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.knowledge import DocStatus, DocType


class KnowledgeDocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    doc_type: DocType
    filename: str
    file_format: str
    status: DocStatus
    error: str | None
    chunk_count: int
    embedding_model: str | None
    is_active: bool
    created_at: datetime


class KnowledgeChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    seq: int
    section: str | None
    text: str


class KnowledgeDocumentDetail(KnowledgeDocumentOut):
    chunks: list[KnowledgeChunkOut]


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=2000)
    k: int = Field(default=5, ge=1, le=20)
    doc_types: list[DocType] | None = None


class SearchResult(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    doc_type: str
    section: str | None
    text: str
    score: float
    cosine_score: float | None
    keyword_score: float | None
