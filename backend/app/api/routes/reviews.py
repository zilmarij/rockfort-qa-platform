import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import RequestContext, org_scope, require
from app.core.permissions import Perm
from app.db.session import get_db
from app.models import Conversation, Evaluation, EvaluationReview, Purpose, ReviewStatus, User
from app.schemas.review import AgreementReport, QueueItem, ReviewCreate, ReviewOut
from app.services import reviews as svc
from app.services.tenancy import get_scoped_or_404, scoped_select

router = APIRouter(tags=["human review"])


@router.get("/api/reviews/queue", response_model=list[QueueItem])
def review_queue(limit: int = Query(default=50, ge=1, le=200),
                 ctx: RequestContext = Depends(require(Perm.REVIEW_WRITE)), db: Session = Depends(get_db)):
    """Pending production evaluations, riskiest first: injection/flagged, then failed, then most violations."""
    org_id = org_scope(ctx)
    q = (select(Evaluation, Conversation, User.full_name)
         .join(Conversation, Conversation.id == Evaluation.conversation_id)
         .outerjoin(User, User.id == Conversation.agent_id)
         .where(Evaluation.org_id == org_id, Conversation.org_id == org_id,
                Evaluation.purpose == Purpose.PRODUCTION, Evaluation.review_status == ReviewStatus.PENDING)
         .order_by(Evaluation.needs_review.desc(), Evaluation.passed.asc(),
                   Evaluation.policy_violation_count.desc(), Evaluation.created_at.asc())
         .limit(limit))
    items = []
    for ev, conv, agent_name in db.execute(q).all():
        reason = ("possible prompt injection" if ev.injection_detected else
                  "flagged for review" if ev.needs_review else
                  f"{ev.policy_violation_count} policy violation(s)" if ev.policy_violation_count else
                  "failed evaluation" if not ev.passed else "routine check")
        items.append(QueueItem(evaluation_id=ev.id, conversation_id=conv.id, external_id=conv.external_id,
                               channel=conv.channel.value, agent_name=agent_name, overall_score=ev.overall_score,
                               passed=ev.passed, needs_review=ev.needs_review,
                               injection_detected=ev.injection_detected,
                               policy_violation_count=ev.policy_violation_count, model=ev.model,
                               created_at=ev.created_at, priority_reason=reason))
    return items


@router.post("/api/evaluations/{evaluation_id}/review", response_model=ReviewOut,
             status_code=status.HTTP_201_CREATED)
def review(evaluation_id: uuid.UUID, body: ReviewCreate, ctx: RequestContext = Depends(require(Perm.REVIEW_WRITE)),
           db: Session = Depends(get_db)):
    ev = get_scoped_or_404(db, Evaluation, evaluation_id, org_scope(ctx))
    return svc.submit_review(db, ev, body, ctx.user.id)


@router.get("/api/evaluations/{evaluation_id}/reviews", response_model=list[ReviewOut])
def review_history(evaluation_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.EVAL_VIEW_ALL)),
                   db: Session = Depends(get_db)):
    get_scoped_or_404(db, Evaluation, evaluation_id, org_scope(ctx))
    return db.scalars(scoped_select(EvaluationReview, org_scope(ctx))
                      .where(EvaluationReview.evaluation_id == evaluation_id)
                      .order_by(EvaluationReview.created_at.desc())).all()


@router.get("/api/reviews/agreement", response_model=AgreementReport)
def agreement(config_id: uuid.UUID | None = None, model: str | None = None, date_from: datetime | None = None,
              date_to: datetime | None = None, ctx: RequestContext = Depends(require(Perm.EVAL_VIEW_ALL)),
              db: Session = Depends(get_db)):
    """AI accuracy against human reviewers (current reviews of production evaluations)."""
    return svc.agreement(db, org_scope(ctx), config_id=config_id, model=model, date_from=date_from,
                         date_to=date_to)
