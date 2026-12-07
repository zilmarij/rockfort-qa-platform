import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.evaluation.output_schema import Verdict


class Thresholds(BaseModel):
    min_accuracy: float = Field(default=0.85, ge=0, le=1)
    min_violation_recall: float = Field(default=0.90, ge=0, le=1)
    min_violation_precision: float = Field(default=0.75, ge=0, le=1)
    max_score_mae: float = Field(default=0.75, ge=0, le=4)
    max_failure_rate: float = Field(default=0.10, ge=0, le=1)


class DatasetCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class DatasetUpdate(BaseModel):
    description: str | None = Field(default=None, max_length=2000)
    is_gate: bool | None = None
    thresholds: Thresholds | None = None


class ExpectedFinding(BaseModel):
    verdict: Verdict
    claim_contains: str | None = Field(default=None, max_length=300)
    message_id: str | None = Field(default=None, pattern=r"^M\d+$")


class DatasetItemCreate(BaseModel):
    conversation_id: uuid.UUID
    label: str | None = Field(default=None, max_length=200)
    expected_passed: bool | None = None
    expected_violation: bool | None = Field(default=None, description="Default: true if a policy_violation "
                                                                      "finding is expected")
    expected_scores: dict[str, int] = Field(default_factory=dict, description="{criterion_key: 1-5}")
    expected_findings: list[ExpectedFinding] = Field(default_factory=list)
    expected_evidence: list[str] = Field(default_factory=list, description="Section names that should be cited")
    notes: str | None = Field(default=None, max_length=2000)


class FromReviewRequest(BaseModel):
    evaluation_id: uuid.UUID
    label: str | None = Field(default=None, max_length=200)


class DatasetItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    label: str | None
    expected_passed: bool | None
    expected_violation: bool | None
    expected_scores: dict
    expected_findings: list[dict]
    expected_evidence: list[str]
    notes: str | None
    source: str
    source_evaluation_id: uuid.UUID | None
    created_at: datetime


class DatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    is_gate: bool
    thresholds: dict
    created_at: datetime
    updated_at: datetime
    item_count: int = 0


class DatasetDetail(DatasetOut):
    items: list[DatasetItemOut] = Field(default_factory=list)


class RunCreate(BaseModel):
    dataset_id: uuid.UUID
    config_id: uuid.UUID
    auto_promote: bool = Field(default=False, description="Promote automatically ONLY if every threshold passes")


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    dataset_id: uuid.UUID
    config_id: uuid.UUID
    status: str
    total: int
    auto_promote: bool
    metrics: dict
    gate: dict
    promotion: dict
    created_at: datetime
    completed_at: datetime | None
    progress: dict = Field(default_factory=dict)


class RunDetail(RunOut):
    item_results: list[dict]


class PlaygroundCreate(BaseModel):
    conversation_id: uuid.UUID
    config_ids: list[uuid.UUID] = Field(min_length=2, max_length=4)


class PlaygroundOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    created_at: datetime
    done: bool
    results: list[dict]
    criteria_differences: list[dict]
