import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.conversation import Channel, SourceFormat, SpeakerRole


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    speaker_role: SpeakerRole
    speaker_name: str | None
    timestamp: datetime | None
    text: str


class ConversationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    external_id: str | None
    channel: Channel
    subject: str | None
    customer_name: str | None
    agent_id: uuid.UUID | None
    agent_name: str | None = None
    agent_ref: str | None
    started_at: datetime | None
    ended_at: datetime | None
    message_count: int
    source_format: SourceFormat
    created_at: datetime


class ConversationDetail(ConversationSummary):
    metadata: dict = Field(validation_alias="metadata_")
    messages: list[MessageOut]


class ConversationPage(BaseModel):
    items: list[ConversationSummary]
    total: int
    limit: int
    offset: int


class ImportBatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    source_format: SourceFormat
    total: int
    imported: int
    duplicates: int
    failed: int
    errors: list[dict]
    warnings: list[dict]
    created_at: datetime
