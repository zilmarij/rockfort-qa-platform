import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import RequestContext, org_scope, require, require_any
from app.core.permissions import Perm
from app.db.session import get_db
from app.models import (AuditLog, ConfigStatus, Conversation, CriteriaSetVersion, Evaluation, EvaluationBatch,
                        EvaluationConfig, EvaluationExecution, EvaluationJob, Message, PromptVersion, Purpose,
                        ReviewStatus, VersionStatus)
from app.schemas.evaluation import (BatchOut, BatchRequest, EnqueueResponse, EvaluateRequest, EvaluationConfigCreate,
                                    EvaluationConfigOut, EvaluationDetail, EvaluationPage, EvaluationSummary,
                                    ExecutionDetail, ExecutionOut, JobOut)
from app.services import jobs as job_svc
from app.services.tenancy import get_scoped_or_404, scoped_select
from app.workers.queue import get_enqueuer

router = APIRouter(tags=["evaluations"])
can_view_configs = require_any(Perm.EVAL_VIEW_ALL, Perm.PLAYGROUND_USE)
can_view_evals = require_any(Perm.EVAL_VIEW_ALL, Perm.EVAL_VIEW_OWN_REVIEWED)


# ------------------------------------------------------------------ configs

@router.get("/api/evaluation-configs", response_model=list[EvaluationConfigOut])
def list_configs(ctx: RequestContext = Depends(can_view_configs), db: Session = Depends(get_db)):
    return db.scalars(scoped_select(EvaluationConfig, org_scope(ctx)).order_by(EvaluationConfig.created_at)).all()


@router.post("/api/evaluation-configs", response_model=EvaluationConfigOut, status_code=status.HTTP_201_CREATED)
def create_config(body: EvaluationConfigCreate, ctx: RequestContext = Depends(require(Perm.PROMPT_MANAGE)),
                  db: Session = Depends(get_db)):
    """Configs are immutable once created (make a new one to change anything), so a config id
    means the same thing forever. New configs start as 'candidate'."""
    org_id = org_scope(ctx)
    for model, vid, label in ((PromptVersion, body.prompt_version_id, "prompt"),
                              (CriteriaSetVersion, body.criteria_version_id, "criteria")):
        v = db.scalar(select(model).where(model.id == vid, model.org_id == org_id))
        if v is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{label} version not found")
        if v.status != VersionStatus.PUBLISHED:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{label} version must be published")
    if db.scalar(select(EvaluationConfig.id).where(EvaluationConfig.org_id == org_id,
                                                   EvaluationConfig.name == body.name)):
        raise HTTPException(status.HTTP_409_CONFLICT, "a config with this name already exists")
    cfg = EvaluationConfig(org_id=org_id, name=body.name, description=body.description, provider=body.provider,
                           model=body.model, prompt_version_id=body.prompt_version_id,
                           criteria_version_id=body.criteria_version_id,
                           settings=body.settings.model_dump(exclude_none=True), pricing=body.pricing.model_dump(),
                           created_by=ctx.user.id)
    db.add(cfg)
    db.add(AuditLog(actor_user_id=ctx.user.id, org_id=org_id, action="evaluation_config.create",
                    detail={"name": body.name, "model": body.model}))
    db.commit()
    return cfg


@router.get("/api/evaluation-configs/{config_id}", response_model=EvaluationConfigOut)
def get_config(config_id: uuid.UUID, ctx: RequestContext = Depends(can_view_configs), db: Session = Depends(get_db)):
    return get_scoped_or_404(db, EvaluationConfig, config_id, org_scope(ctx))


def _resolve_config(db: Session, org_id: uuid.UUID, config_id: uuid.UUID | None) -> EvaluationConfig:
    if config_id:
        return get_scoped_or_404(db, EvaluationConfig, config_id, org_id)
    cfg = db.scalar(scoped_select(EvaluationConfig, org_id).where(EvaluationConfig.status == ConfigStatus.ACTIVE))
    if cfg is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "no active evaluation config; pass config_id")
    return cfg


# ------------------------------------------------------------------ run evaluations

@router.post("/api/evaluations", response_model=EnqueueResponse, status_code=status.HTTP_202_ACCEPTED)
async def evaluate(body: EvaluateRequest, ctx: RequestContext = Depends(require(Perm.EVAL_RUN)),
                   db: Session = Depends(get_db), enqueuer=Depends(get_enqueuer)):
    """Queues one evaluation and returns at once; poll the job or the evaluation list."""
    org_id = org_scope(ctx)
    get_scoped_or_404(db, Conversation, body.conversation_id, org_id)
    cfg = _resolve_config(db, org_id, body.config_id)
    res = job_svc.create_jobs(db, org_id=org_id, config=cfg, conversation_ids=[body.conversation_id],
                              purpose=Purpose.PRODUCTION, requested_by=ctx.user.id, force=body.force)
    await enqueuer.enqueue([j.id for j in res.jobs])
    for j in res.jobs:
        db.refresh(j)
    return EnqueueResponse(jobs=res.jobs, skipped=res.skipped)


@router.post("/api/evaluations/batch", response_model=EnqueueResponse, status_code=status.HTTP_202_ACCEPTED)
async def evaluate_batch(body: BatchRequest, ctx: RequestContext = Depends(require(Perm.EVAL_RUN_BATCH)),
                         db: Session = Depends(get_db), enqueuer=Depends(get_enqueuer)):
    org_id = org_scope(ctx)
    cfg = _resolve_config(db, org_id, body.config_id)
    q = scoped_select(Conversation, org_id)
    if body.conversation_ids:
        q = q.where(Conversation.id.in_(body.conversation_ids))  # another org's ids simply do not match
    f = body.filters
    if f:
        if f.channel:
            q = q.where(Conversation.channel == f.channel)
        if f.date_from:
            q = q.where(Conversation.started_at >= f.date_from)
        if f.date_to:
            q = q.where(Conversation.started_at <= f.date_to)
    ids = list(db.scalars(q.with_only_columns(Conversation.id).order_by(Conversation.started_at)
                          .limit(f.limit if f else 1000)))
    if not ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "no conversations match")
    batch = EvaluationBatch(org_id=org_id, name=body.name or f"Batch of {len(ids)}", config_id=cfg.id,
                            created_by=ctx.user.id)
    db.add(batch)
    db.flush()
    res = job_svc.create_jobs(db, org_id=org_id, config=cfg, conversation_ids=ids, purpose=Purpose.PRODUCTION,
                              requested_by=ctx.user.id, force=body.force, batch=batch)
    await enqueuer.enqueue([j.id for j in res.jobs])
    for j in res.jobs:
        db.refresh(j)
    return EnqueueResponse(jobs=res.jobs, skipped=res.skipped, batch_id=batch.id)


@router.get("/api/evaluation-batches/{batch_id}", response_model=BatchOut)
def get_batch(batch_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.EVAL_VIEW_ALL)),
              db: Session = Depends(get_db)):
    b = get_scoped_or_404(db, EvaluationBatch, batch_id, org_scope(ctx))
    rows = db.execute(select(EvaluationJob.status, func.count()).where(EvaluationJob.batch_id == b.id)
                      .group_by(EvaluationJob.status)).all()
    by_status = {(k.value if hasattr(k, "value") else k): v for k, v in rows}
    done = not any(by_status.get(s, 0) for s in ("queued", "running"))
    return BatchOut(id=b.id, name=b.name, config_id=b.config_id, total=b.total, skipped=b.skipped,
                    created_at=b.created_at, by_status=by_status, done=done)


# ------------------------------------------------------------------ jobs

@router.get("/api/evaluation-jobs", response_model=list[JobOut])
def list_jobs(status_: str | None = Query(default=None, alias="status"), batch_id: uuid.UUID | None = None,
              limit: int = Query(default=50, ge=1, le=500),
              ctx: RequestContext = Depends(require(Perm.EVAL_VIEW_ALL)), db: Session = Depends(get_db)):
    q = scoped_select(EvaluationJob, org_scope(ctx))
    if status_:
        q = q.where(EvaluationJob.status == status_)
    if batch_id:
        q = q.where(EvaluationJob.batch_id == batch_id)
    return db.scalars(q.order_by(EvaluationJob.created_at.desc()).limit(limit)).all()


@router.get("/api/evaluation-jobs/{job_id}", response_model=JobOut)
def get_job(job_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.EVAL_VIEW_ALL)),
            db: Session = Depends(get_db)):
    return get_scoped_or_404(db, EvaluationJob, job_id, org_scope(ctx))


@router.post("/api/evaluation-jobs/{job_id}/cancel", response_model=JobOut)
def cancel(job_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.EVAL_RUN)), db: Session = Depends(get_db)):
    return job_svc.cancel_job(db, get_scoped_or_404(db, EvaluationJob, job_id, org_scope(ctx)), ctx.user.id)


@router.post("/api/evaluation-jobs/{job_id}/retry", response_model=JobOut)
async def retry(job_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.EVAL_RUN)),
                db: Session = Depends(get_db), enqueuer=Depends(get_enqueuer)):
    job = job_svc.retry_job(db, get_scoped_or_404(db, EvaluationJob, job_id, org_scope(ctx)), ctx.user.id)
    await enqueuer.enqueue([job.id])
    db.refresh(job)
    return job


# ------------------------------------------------------------------ results

def _visible_evaluations(ctx: RequestContext):
    q = scoped_select(Evaluation, org_scope(ctx))
    if not ctx.can(Perm.EVAL_VIEW_ALL):
        # Support agents: own conversations, production only, and only after a human reviewed them.
        q = (q.join(Conversation, Conversation.id == Evaluation.conversation_id)
             .where(Conversation.agent_id == ctx.user.id, Evaluation.purpose == Purpose.PRODUCTION,
                    Evaluation.review_status.in_([ReviewStatus.APPROVED, ReviewStatus.CORRECTED])))
    return q


@router.get("/api/evaluations", response_model=EvaluationPage)
def list_evaluations(
    conversation_id: uuid.UUID | None = None, config_id: uuid.UUID | None = None,
    purpose: Purpose = Purpose.PRODUCTION, passed: bool | None = None, needs_review: bool | None = None,
    review_status: ReviewStatus | None = None,
    limit: int = Query(default=25, ge=1, le=100), offset: int = Query(default=0, ge=0),
    ctx: RequestContext = Depends(can_view_evals), db: Session = Depends(get_db),
):
    q = _visible_evaluations(ctx).where(Evaluation.purpose == purpose)
    for col, val in ((Evaluation.conversation_id, conversation_id), (Evaluation.config_id, config_id),
                     (Evaluation.passed, passed), (Evaluation.needs_review, needs_review),
                     (Evaluation.review_status, review_status)):
        if val is not None:
            q = q.where(col == val)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.order_by(Evaluation.created_at.desc()).limit(limit).offset(offset)).all()
    return EvaluationPage(items=[EvaluationSummary.model_validate(r) for r in rows], total=total, limit=limit,
                          offset=offset)


@router.get("/api/evaluations/{evaluation_id}", response_model=EvaluationDetail)
def get_evaluation(evaluation_id: uuid.UUID, ctx: RequestContext = Depends(can_view_evals),
                   db: Session = Depends(get_db)):
    ev = db.scalar(_visible_evaluations(ctx).where(Evaluation.id == evaluation_id))
    if ev is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evaluation not found")
    out = EvaluationDetail.model_validate(ev)
    msgs = db.scalars(select(Message).where(Message.conversation_id == ev.conversation_id,
                                            Message.org_id == ev.org_id).order_by(Message.seq))
    out.messages = [{"id": f"M{m.seq}", "role": m.speaker_role.value, "name": m.speaker_name,
                     "timestamp": m.timestamp, "text": m.text} for m in msgs]
    from app.schemas.review import ReviewOut
    from app.services.reviews import current_review
    rev = current_review(db, ev.id)
    out.current_review = ReviewOut.model_validate(rev).model_dump(mode="json") if rev else None
    return out


# ------------------------------------------------------------------ observability

@router.get("/api/executions", response_model=list[ExecutionOut])
def list_executions(job_id: uuid.UUID | None = None, status_: str | None = Query(default=None, alias="status"),
                    limit: int = Query(default=50, ge=1, le=500),
                    ctx: RequestContext = Depends(require(Perm.OBSERVABILITY_READ)), db: Session = Depends(get_db)):
    q = scoped_select(EvaluationExecution, org_scope(ctx))
    if job_id:
        q = q.where(EvaluationExecution.job_id == job_id)
    if status_:
        q = q.where(EvaluationExecution.status == status_)
    return db.scalars(q.order_by(EvaluationExecution.started_at.desc()).limit(limit)).all()


@router.get("/api/executions/{execution_id}", response_model=ExecutionDetail)
def get_execution(execution_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.OBSERVABILITY_READ)),
                  db: Session = Depends(get_db)):
    return get_scoped_or_404(db, EvaluationExecution, execution_id, org_scope(ctx))
