import re
import uuid
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.conversation import Channel
from app.models.versioning import VersionStatus


# ------------------------------------------------------------------ criteria

class CriterionType(str, Enum):
    CONTENT = "content"   # what the agent stated/promised: verified against documents
    CONDUCT = "conduct"   # what the agent did or failed to do: greeting, verification, closing...


class PinnedSection(BaseModel):
    """Evidence that always accompanies this criterion (see "criteria anchors" in the README)."""
    document_id: uuid.UUID
    section: str | None = Field(default=None, max_length=500,
                                description="Heading path prefix, e.g. 'Refund Policy > Identity verification'. "
                                            "Omit to pin the whole document.")


class Anchors(BaseModel):
    pinned_sections: list[PinnedSection] = Field(default_factory=list, max_length=5)
    search_hints: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("search_hints")
    @classmethod
    def _hints(cls, v):
        return [h.strip()[:300] for h in v if h.strip()]


class CriterionDef(BaseModel):
    key: str = Field(min_length=2, max_length=50, pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(min_length=5, max_length=1000, description="What good looks like; shown to the LLM")
    type: CriterionType
    weight: float = Field(gt=0, le=100)
    pass_score: int = Field(ge=1, le=5, description="Minimum 1-5 score for this criterion to pass")
    mandatory: bool = Field(default=False, description="Failing a mandatory criterion fails the whole conversation")
    channels: list[Channel] = Field(default_factory=lambda: list(Channel),
                                    description="Channels this criterion applies to")
    rule: str | None = Field(default=None, max_length=2000,
                             description="Concrete requirement rendered into the prompt (e.g. conduct steps)")
    anchors: Anchors = Field(default_factory=Anchors)

    @field_validator("channels")
    @classmethod
    def _channels(cls, v):
        if not v:
            raise ValueError("at least one channel is required")
        return sorted(set(v), key=lambda c: c.value)


class CriteriaContent(BaseModel):
    criteria: list[CriterionDef] = Field(min_length=1, max_length=20)
    pass_threshold: float = Field(default=70, ge=0, le=100)

    @model_validator(mode="after")
    def _unique_keys(self):
        keys = [c.key for c in self.criteria]
        dupes = {k for k in keys if keys.count(k) > 1}
        if dupes:
            raise ValueError(f"duplicate criterion keys: {', '.join(sorted(dupes))}")
        return self


class CriteriaSetCreate(CriteriaContent):
    name: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    change_note: str | None = Field(default=None, max_length=500)


class CriteriaVersionUpdate(CriteriaContent):
    change_note: str | None = Field(default=None, max_length=500)


class CriteriaVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    criteria_set_id: uuid.UUID
    version: int
    status: VersionStatus
    criteria: list[CriterionDef]
    pass_threshold: float
    change_note: str | None
    created_by: uuid.UUID | None
    created_at: datetime
    published_at: datetime | None


class CriteriaSetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    created_at: datetime
    latest_published_version: int | None = None
    has_draft: bool = False


class CriteriaSetDetail(CriteriaSetOut):
    versions: list[CriteriaVersionOut]


# ------------------------------------------------------------------ prompts

REQUIRED_PLACEHOLDERS = ("{{criteria}}", "{{evidence}}", "{{transcript}}")
_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
ALLOWED_PLACEHOLDERS = {"criteria", "evidence", "transcript", "channel", "org_name", "pass_threshold"}


class PromptContent(BaseModel):
    system_prompt: str = Field(min_length=20, max_length=20_000)
    user_template: str = Field(min_length=20, max_length=20_000)

    @model_validator(mode="after")
    def _placeholders(self):
        missing = [p for p in REQUIRED_PLACEHOLDERS if p not in self.user_template]
        if missing:
            raise ValueError(f"user_template must contain {', '.join(missing)}")
        unknown = set(_PLACEHOLDER.findall(self.user_template + self.system_prompt)) - ALLOWED_PLACEHOLDERS
        if unknown:
            raise ValueError(f"unknown placeholders: {', '.join('{{' + u + '}}' for u in sorted(unknown))}")
        if "{{transcript}}" in self.system_prompt:
            # Untrusted transcript text must never sit in the system (instruction) role.
            raise ValueError("{{transcript}} is not allowed in system_prompt")
        return self


class PromptTemplateCreate(PromptContent):
    name: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    change_note: str | None = Field(default=None, max_length=500)


class PromptVersionUpdate(PromptContent):
    change_note: str | None = Field(default=None, max_length=500)


class PromptVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    template_id: uuid.UUID
    version: int
    status: VersionStatus
    system_prompt: str
    user_template: str
    change_note: str | None
    created_by: uuid.UUID | None
    created_at: datetime
    published_at: datetime | None


class PromptTemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    created_at: datetime
    latest_published_version: int | None = None
    has_draft: bool = False


class PromptTemplateDetail(PromptTemplateOut):
    versions: list[PromptVersionOut]


class NewVersionRequest(BaseModel):
    from_version_id: uuid.UUID | None = Field(default=None, description="Copy this version; default = latest")
    change_note: str | None = Field(default=None, max_length=500)
