"""The one internal shape every input format is converted into.

Parsers only turn bytes into dicts; all validation and normalization
(speaker aliases, timestamps, channel names, size limits) happens here,
so JSON, CSV and TXT behave identically.
"""
import hashlib
import json
from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.conversation import Channel, SpeakerRole

MAX_MESSAGE_CHARS = 20_000
MAX_MESSAGES = 500

SPEAKER_ALIASES = {
    "agent": SpeakerRole.AGENT, "support": SpeakerRole.AGENT, "rep": SpeakerRole.AGENT,
    "representative": SpeakerRole.AGENT, "advisor": SpeakerRole.AGENT, "staff": SpeakerRole.AGENT,
    "customer": SpeakerRole.CUSTOMER, "client": SpeakerRole.CUSTOMER, "user": SpeakerRole.CUSTOMER,
    "caller": SpeakerRole.CUSTOMER,
    "system": SpeakerRole.SYSTEM, "bot": SpeakerRole.SYSTEM, "ivr": SpeakerRole.SYSTEM,
}

CHANNEL_ALIASES = {
    "phone": Channel.PHONE, "call": Channel.PHONE, "voice": Channel.PHONE,
    "email": Channel.EMAIL, "e-mail": Channel.EMAIL, "mail": Channel.EMAIL,
    "chat": Channel.CHAT, "live_chat": Channel.CHAT, "livechat": Channel.CHAT, "live chat": Channel.CHAT,
}

_TS_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M")


def parse_timestamp(value) -> datetime | None:
    """ISO-8601 or a few common formats. Naive times are treated as UTC."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            for fmt in _TS_FORMATS:
                try:
                    dt = datetime.strptime(s, fmt)
                    break
                except ValueError:
                    continue
            else:
                raise ValueError(f"unrecognised timestamp '{value}'")
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class NormalizedMessage(BaseModel):
    speaker_role: SpeakerRole
    speaker_name: str | None = None
    timestamp: datetime | None = None
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)

    @field_validator("speaker_role", mode="before")
    @classmethod
    def _role(cls, v):
        key = str(v or "").strip().lower()
        if key not in SPEAKER_ALIASES:
            raise ValueError(f"unknown speaker '{v}' (expected agent, customer or system)")
        return SPEAKER_ALIASES[key]

    @field_validator("timestamp", mode="before")
    @classmethod
    def _ts(cls, v):
        return parse_timestamp(v)

    @field_validator("text", mode="before")
    @classmethod
    def _text(cls, v):
        return str(v or "").strip()

    @field_validator("speaker_name", mode="before")
    @classmethod
    def _name(cls, v):
        v = str(v).strip() if v is not None else ""
        return v or None


class NormalizedConversation(BaseModel):
    external_id: str | None = Field(default=None, max_length=120)
    channel: Channel
    subject: str | None = Field(default=None, max_length=300)
    customer_name: str | None = Field(default=None, max_length=200)
    agent_email: str | None = None  # resolved to a user id by the importer
    started_at: datetime | None = None
    ended_at: datetime | None = None
    metadata: dict = Field(default_factory=dict)
    messages: list[NormalizedMessage] = Field(min_length=1, max_length=MAX_MESSAGES)

    @field_validator("channel", mode="before")
    @classmethod
    def _channel(cls, v):
        key = str(v or "").strip().lower()
        if key not in CHANNEL_ALIASES:
            raise ValueError(f"unknown channel '{v}' (expected phone, email or chat)")
        return CHANNEL_ALIASES[key]

    @field_validator("started_at", "ended_at", mode="before")
    @classmethod
    def _ts(cls, v):
        return parse_timestamp(v)

    @field_validator("external_id", "subject", "customer_name", "agent_email", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        v = str(v).strip() if v is not None else ""
        return v or None

    @model_validator(mode="after")
    def _derive_times(self):
        stamps = [m.timestamp for m in self.messages if m.timestamp]
        if self.started_at is None and stamps:
            self.started_at = min(stamps)
        if self.ended_at is None and stamps:
            self.ended_at = max(stamps)
        return self

    def content_hash(self) -> str:
        """Fingerprint of what was said, by whom, when, on which channel.
        Independent of file format, so the same chat uploaded as JSON and as CSV is one conversation."""
        canonical = {
            "channel": self.channel.value,
            "messages": [
                [m.speaker_role.value, m.timestamp.isoformat() if m.timestamp else None, " ".join(m.text.split())]
                for m in self.messages
            ],
        }
        return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()
