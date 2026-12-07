import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.evaluation.output_schema import Verdict
from app.models.evaluation import ReviewStatus


class CriterionOverride(BaseModel):
    key: str
    score: int = Field(ge=1, le=5)
    reason: str = Field(min_length=5, max_length=1000, description="Required: why the AI score was wrong")


class ClaimDecision(BaseModel):
    index: int = Field(ge=0, description="Position of the claim in the evaluation's claims list")
    decision: Literal["accept", "reject"]
    corrected_verdict: Verdict | None = None
    note: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _reject_needs_detail(self):
        if self.decision == "reject" and not (self.corrected_verdict or (self.note and self.note.strip())):
            raise ValueError("a rejected claim needs a corrected_verdict or a note")
        return self


class ReviewCreate(BaseModel):
    decision: Literal["approved", "corrected", "rejected"]
    criterion_overrides: list[CriterionOverride] = Field(default_factory=list)
    claim_decisions: list[ClaimDecision] = Field(default_factory=list)
    feedback: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def _consistent(self):
        rejected_claims = any(c.decision == "reject" for c in self.claim_decisions)
        if self.decision == "approved" and (self.criterion_overrides or rejected_claims):
            raise ValueError("'approved' means the AI was right; use 'corrected' when changing scores or verdicts")
        if self.decision == "corrected" and not (self.criterion_overrides or rejected_claims):
            raise ValueError("'corrected' needs at least one score override or rejected claim")
        if self.decision == "rejected":
            if not (self.feedback and self.feedback.strip()):
                raise ValueError("'rejected' needs feedback explaining why the evaluation is unusable")
            if self.criterion_overrides or self.claim_decisions:
                raise ValueError("a rejected evaluation has no corrected scores; explain in feedback instead")
        keys = [o.key for o in self.criterion_overrides]
        if len(keys) != len(set(keys)):
            raise ValueError("each criterion can be overridden once")
        idx = [c.index for c in self.claim_decisions]
        if len(idx) != len(set(idx)):
            raise ValueError("each claim can be decided once")
        return self


class ReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    evaluation_id: uuid.UUID
    reviewer_id: uuid.UUID | None
    decision: ReviewStatus
    is_current: bool
    criterion_overrides: list[dict]
    claim_decisions: list[dict]
    feedback: str | None
    human_overall_score: float | None
    human_passed: bool | None
    human_mandatory_failed: list[str]
    human_criterion_results: list[dict]
    human_claims: list[dict]
    created_at: datetime


class QueueItem(BaseModel):
    evaluation_id: uuid.UUID
    conversation_id: uuid.UUID
    external_id: str | None
    channel: str
    agent_name: str | None
    overall_score: float
    passed: bool
    needs_review: bool
    injection_detected: bool
    policy_violation_count: int
    model: str
    created_at: datetime
    priority_reason: str


class CriterionAgreement(BaseModel):
    key: str
    reviewed: int
    override_rate: float
    mean_abs_gap: float      # on the 1-5 scale
    mean_signed_gap: float   # AI minus human: > 0 = AI too lenient, < 0 = AI too harsh


class AgreementReport(BaseModel):
    reviewed: int
    approved: int
    corrected: int
    rejected: int
    pass_fail_agreement: float | None
    cohens_kappa: float | None
    mean_abs_overall_gap: float | None
    claim_acceptance_rate: float | None
    claims_decided: int
    criteria: list[CriterionAgreement]
