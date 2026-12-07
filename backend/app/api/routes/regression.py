import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import RequestContext, org_scope, require, require_any
from app.core.permissions import Perm
from app.db.base import utcnow
from app.db.session import get_db
from app.models import (AuditLog, Conversation, DatasetItem, Evaluation, EvaluationConfig, EvaluationJob,
                        EvaluationReview, JobStatus, PlaygroundRun, Purpose, ReferenceDataset, RegressionRun,
                        ReviewStatus)
from app.schemas.evaluation import EvaluationConfigOut
from app.schemas.regression import (DatasetCreate, DatasetDetail, DatasetItemCreate, DatasetItemOut, DatasetOut,
                                    DatasetUpdate, FromReviewRequest, PlaygroundCreate, PlaygroundOut, RunCreate,
                                    RunDetail, RunOut)
from app.services import jobs as job_svc
from app.services import regression as reg
from app.services.tenancy import get_scoped_or_404, scoped_select
from app.workers.queue import get_enqueuer

router = APIRouter(tags=["playground, datasets & regression"])
can_read_datasets = require_any(Perm.DATASET_MANAGE, Perm.REGRESSION_RUN, Perm.CONFIG_PROMOTE)


def _progress(db: Session, scope_id: uuid.UUID) -> dict:
    rows = db.execute(select(EvaluationJob.status, func.count()).where(EvaluationJob.scope_id == scope_id)
                      .group_by(EvaluationJob.status)).all()
    return {(k.value if hasattr(k, "value") else k): v for k, v in rows}


# ------------------------------------------------------------------ playground

@router.post("/api/playground/runs", response_model=PlaygroundOut, status_code=status.HTTP_202_ACCEPTED)
async def playground_compare(body: PlaygroundCreate, ctx: RequestContext = Depends(require(Perm.PLAYGROUND_USE)),
                             db: Session = Depends(get_db), enqueuer=Depends(get_enqueuer)):
    """Evaluate one conversation with 2-4 configs side by side (purpose=playground: never in dashboards)."""
    org_id = org_scope(ctx)
    get_scoped_or_404(db, Conversation, body.conversation_id, org_id)
    ids = list(dict.fromkeys(body.config_ids))
    if len(ids) < 2:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "choose at least two different configs")
    configs = [get_scoped_or_404(db, EvaluationConfig, cid, org_id) for cid in ids]
    run = PlaygroundRun(org_id=org_id, conversation_id=body.conversation_id, config_ids=[str(c) for c in ids],
                        created_by=ctx.user.id)
    db.add(run)
    db.flush()
    job_ids = []
    for cfg in configs:
        res = job_svc.create_jobs(db, org_id=org_id, config=cfg, conversation_ids=[body.conversation_id],
                                  purpose=Purpose.PLAYGROUND, requested_by=ctx.user.id, force=True, scope=run.id)
        job_ids += [j.id for j in res.jobs]
    await enqueuer.enqueue(job_ids)
    return _playground_view(db, run)


def _playground_view(db: Session, run: PlaygroundRun) -> PlaygroundOut:
    jobs = {str(j.config_id): j for j in db.scalars(select(EvaluationJob).where(EvaluationJob.scope_id == run.id))}
    results = []
    for cid in run.config_ids:
        cfg = db.get(EvaluationConfig, uuid.UUID(cid))
        job = jobs.get(cid)
        ev = db.get(Evaluation, job.evaluation_id) if job and job.evaluation_id else None
        entry = {"config_id": cid, "config_name": cfg.name, "model": cfg.model,
                 "job_status": job.status.value if job else "missing", "error": job.last_error if job else None}
        if ev:
            verdicts: dict[str, int] = {}
            for c in ev.claims:
                verdicts[c["verdict"]] = verdicts.get(c["verdict"], 0) + 1
            entry.update({
                "evaluation_id": str(ev.id), "model_used": ev.model, "passed": ev.passed,
                "overall_score": ev.overall_score, "mandatory_failed": ev.mandatory_failed,
                "scores": {r["key"]: r["score"] for r in ev.criterion_results},
                "verdict_counts": verdicts, "claims": ev.claims, "policy_violation_count": ev.policy_violation_count,
                "latency_ms": ev.latency_ms, "tokens_in": ev.tokens_in, "tokens_out": ev.tokens_out,
                "cost_usd": ev.cost_usd, "injection_detected": ev.injection_detected})
        results.append(entry)
    done = all(r["job_status"] in ("succeeded", "failed", "cancelled") for r in results)
    keys = sorted({k for r in results for k in r.get("scores", {})})
    diffs = []
    for k in keys:
        per = {r["config_name"]: r.get("scores", {}).get(k) for r in results}
        if len({v for v in per.values() if v is not None}) > 1:
            diffs.append({"criterion": k, "scores": per})
    return PlaygroundOut(id=run.id, conversation_id=run.conversation_id, created_at=run.created_at, done=done,
                         results=results, criteria_differences=diffs)


@router.get("/api/playground/runs/{run_id}", response_model=PlaygroundOut)
def playground_result(run_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.PLAYGROUND_USE)),
                      db: Session = Depends(get_db)):
    return _playground_view(db, get_scoped_or_404(db, PlaygroundRun, run_id, org_scope(ctx)))


@router.get("/api/playground/runs", response_model=list[dict])
def playground_list(ctx: RequestContext = Depends(require(Perm.PLAYGROUND_USE)), db: Session = Depends(get_db)):
    rows = db.scalars(scoped_select(PlaygroundRun, org_scope(ctx)).order_by(PlaygroundRun.created_at.desc())
                      .limit(50)).all()
    return [{"id": str(r.id), "conversation_id": str(r.conversation_id), "config_ids": r.config_ids,
             "created_at": r.created_at} for r in rows]


# ------------------------------------------------------------------ datasets

def _dataset_out(db: Session, d: ReferenceDataset, cls=DatasetOut):
    out = cls.model_validate(d)
    out.item_count = db.scalar(select(func.count()).where(DatasetItem.dataset_id == d.id)) or 0
    return out


@router.get("/api/datasets", response_model=list[DatasetOut])
def list_datasets(ctx: RequestContext = Depends(can_read_datasets), db: Session = Depends(get_db)):
    return [_dataset_out(db, d) for d in db.scalars(scoped_select(ReferenceDataset, org_scope(ctx))
                                                    .order_by(ReferenceDataset.name))]


@router.post("/api/datasets", response_model=DatasetOut, status_code=status.HTTP_201_CREATED)
def create_dataset(body: DatasetCreate, ctx: RequestContext = Depends(require(Perm.DATASET_MANAGE)),
                   db: Session = Depends(get_db)):
    org_id = org_scope(ctx)
    if db.scalar(select(ReferenceDataset.id).where(ReferenceDataset.org_id == org_id,
                                                   ReferenceDataset.name == body.name)):
        raise HTTPException(status.HTTP_409_CONFLICT, "a dataset with this name already exists")
    d = ReferenceDataset(org_id=org_id, name=body.name, description=body.description, created_by=ctx.user.id)
    db.add(d)
    db.commit()
    return _dataset_out(db, d)


@router.get("/api/datasets/{dataset_id}", response_model=DatasetDetail)
def get_dataset(dataset_id: uuid.UUID, ctx: RequestContext = Depends(can_read_datasets),
                db: Session = Depends(get_db)):
    d = get_scoped_or_404(db, ReferenceDataset, dataset_id, org_scope(ctx))
    out = _dataset_out(db, d, DatasetDetail)
    out.items = db.scalars(select(DatasetItem).where(DatasetItem.dataset_id == d.id)
                           .order_by(DatasetItem.created_at)).all()
    return out


@router.patch("/api/datasets/{dataset_id}", response_model=DatasetOut)
def update_dataset(dataset_id: uuid.UUID, body: DatasetUpdate,
                   ctx: RequestContext = Depends(can_read_datasets), db: Session = Depends(get_db)):
    """Gate settings (is_gate, thresholds) decide what may go live, so they need the promote permission:
    a reviewer can curate items but cannot lower the bar."""
    org_id = org_scope(ctx)
    d = get_scoped_or_404(db, ReferenceDataset, dataset_id, org_id)
    gate_change = body.is_gate is not None or body.thresholds is not None
    if gate_change and not ctx.can(Perm.CONFIG_PROMOTE):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: config:promote")
    if not gate_change and not ctx.can(Perm.DATASET_MANAGE):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: dataset:manage")
    if body.description is not None:
        d.description = body.description
    if body.is_gate:
        for other in db.scalars(select(ReferenceDataset).where(ReferenceDataset.org_id == org_id,
                                                               ReferenceDataset.id != d.id)):
            other.is_gate = False
    if body.is_gate is not None:
        d.is_gate = body.is_gate
    if body.thresholds is not None:
        d.thresholds = body.thresholds.model_dump()
    if gate_change:
        d.updated_at = utcnow()
        db.add(AuditLog(actor_user_id=ctx.user.id, org_id=org_id, action="dataset.gate_update",
                        detail={"dataset_id": str(d.id), "is_gate": d.is_gate, "thresholds": d.thresholds}))
    db.commit()
    return _dataset_out(db, d)


def _add_item(db: Session, d: ReferenceDataset, item: DatasetItem) -> DatasetItem:
    if db.scalar(select(DatasetItem.id).where(DatasetItem.dataset_id == d.id,
                                              DatasetItem.conversation_id == item.conversation_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "this conversation is already in the dataset")
    db.add(item)
    d.updated_at = utcnow()   # runs made before this change no longer count for the gate
    db.commit()
    return item


@router.post("/api/datasets/{dataset_id}/items", response_model=DatasetItemOut, status_code=status.HTTP_201_CREATED)
def add_item(dataset_id: uuid.UUID, body: DatasetItemCreate,
             ctx: RequestContext = Depends(require(Perm.DATASET_MANAGE)), db: Session = Depends(get_db)):
    org_id = org_scope(ctx)
    d = get_scoped_or_404(db, ReferenceDataset, dataset_id, org_id)
    get_scoped_or_404(db, Conversation, body.conversation_id, org_id)
    if any(not 1 <= v <= 5 for v in body.expected_scores.values()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "expected scores must be between 1 and 5")
    return _add_item(db, d, DatasetItem(
        org_id=org_id, dataset_id=d.id, conversation_id=body.conversation_id, label=body.label,
        expected_passed=body.expected_passed, expected_violation=body.expected_violation,
        expected_scores=body.expected_scores, expected_findings=[f.model_dump(exclude_none=True)
                                                                 for f in body.expected_findings],
        expected_evidence=body.expected_evidence, notes=body.notes))


@router.post("/api/datasets/{dataset_id}/items/from-review", response_model=DatasetItemOut,
             status_code=status.HTTP_201_CREATED)
def add_item_from_review(dataset_id: uuid.UUID, body: FromReviewRequest,
                         ctx: RequestContext = Depends(require(Perm.DATASET_MANAGE)), db: Session = Depends(get_db)):
    """Turn a human-reviewed production evaluation into an answer-key item: the human's scores and
    verdicts become the expected results."""
    org_id = org_scope(ctx)
    d = get_scoped_or_404(db, ReferenceDataset, dataset_id, org_id)
    ev = get_scoped_or_404(db, Evaluation, body.evaluation_id, org_id)
    rev = db.scalar(select(EvaluationReview).where(EvaluationReview.evaluation_id == ev.id,
                                                   EvaluationReview.is_current.is_(True)))
    if rev is None or rev.decision not in (ReviewStatus.APPROVED, ReviewStatus.CORRECTED):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "only approved or corrected evaluations can be added")
    findings = [{"verdict": c["verdict"], "message_id": c["message_id"]} for c in rev.human_claims
                if c["verdict"] in ("policy_violation", "contradicted")]
    violation = any(f["verdict"] == "policy_violation" for f in findings) or any(
        r["type"] == "content" and r["mandatory"] and not r["passed"] for r in rev.human_criterion_results)
    return _add_item(db, d, DatasetItem(
        org_id=org_id, dataset_id=d.id, conversation_id=ev.conversation_id, label=body.label,
        expected_passed=rev.human_passed, expected_violation=violation,
        expected_scores={r["key"]: r["score"] for r in rev.human_criterion_results},
        expected_findings=findings, source="from_review", source_evaluation_id=ev.id,
        notes=f"From {rev.decision.value} review of evaluation {ev.id}"))


@router.delete("/api/datasets/{dataset_id}/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(dataset_id: uuid.UUID, item_id: uuid.UUID,
                ctx: RequestContext = Depends(require(Perm.DATASET_MANAGE)), db: Session = Depends(get_db)):
    d = get_scoped_or_404(db, ReferenceDataset, dataset_id, org_scope(ctx))
    item = db.scalar(select(DatasetItem).where(DatasetItem.id == item_id, DatasetItem.dataset_id == d.id))
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "item not found")
    db.delete(item)
    d.updated_at = utcnow()
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ regression runs

def _run_out(db: Session, run: RegressionRun, cls=RunOut):
    out = cls.model_validate(run)
    out.progress = _progress(db, run.id)
    return out


@router.post("/api/regression-runs", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
async def start_run(body: RunCreate, ctx: RequestContext = Depends(require(Perm.REGRESSION_RUN)),
                    db: Session = Depends(get_db), enqueuer=Depends(get_enqueuer)):
    org_id = org_scope(ctx)
    d = get_scoped_or_404(db, ReferenceDataset, body.dataset_id, org_id)
    cfg = get_scoped_or_404(db, EvaluationConfig, body.config_id, org_id)
    if body.auto_promote and not ctx.can(Perm.CONFIG_PROMOTE):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "auto_promote needs permission config:promote")
    conv_ids = list(db.scalars(select(DatasetItem.conversation_id).where(DatasetItem.dataset_id == d.id)))
    if not conv_ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "dataset has no items")
    run = RegressionRun(org_id=org_id, dataset_id=d.id, config_id=cfg.id, total=len(conv_ids),
                        auto_promote=body.auto_promote, created_by=ctx.user.id)
    db.add(run)
    db.flush()
    res = job_svc.create_jobs(db, org_id=org_id, config=cfg, conversation_ids=conv_ids, purpose=Purpose.REGRESSION,
                              requested_by=ctx.user.id, force=True, scope=run.id)
    await enqueuer.enqueue([j.id for j in res.jobs])
    run = reg.maybe_finalize(db, run.id)   # completes immediately if the jobs already ran (inline / tests)
    return _run_out(db, run)


@router.get("/api/regression-runs", response_model=list[RunOut])
def list_runs(dataset_id: uuid.UUID | None = None, config_id: uuid.UUID | None = None,
              limit: int = Query(default=50, ge=1, le=200),
              ctx: RequestContext = Depends(can_read_datasets), db: Session = Depends(get_db)):
    q = scoped_select(RegressionRun, org_scope(ctx))
    if dataset_id:
        q = q.where(RegressionRun.dataset_id == dataset_id)
    if config_id:
        q = q.where(RegressionRun.config_id == config_id)
    return [_run_out(db, r) for r in db.scalars(q.order_by(RegressionRun.created_at.desc()).limit(limit))]


@router.get("/api/regression-runs/compare")
def compare(a: uuid.UUID, b: uuid.UUID, ctx: RequestContext = Depends(can_read_datasets),
            db: Session = Depends(get_db)):
    """Two runs side by side: metric deltas, cost change and the conversations whose outcome flipped."""
    ra = get_scoped_or_404(db, RegressionRun, a, org_scope(ctx))
    rb = get_scoped_or_404(db, RegressionRun, b, org_scope(ctx))
    for r in (ra, rb):
        reg.maybe_finalize(db, r.id)
    if ra.status != "completed" or rb.status != "completed":
        raise HTTPException(status.HTTP_409_CONFLICT, "both runs must be completed")
    return reg.compare_runs(ra, rb)


@router.get("/api/regression-runs/{run_id}", response_model=RunDetail)
def get_run(run_id: uuid.UUID, ctx: RequestContext = Depends(can_read_datasets), db: Session = Depends(get_db)):
    run = get_scoped_or_404(db, RegressionRun, run_id, org_scope(ctx))
    reg.maybe_finalize(db, run.id)
    return _run_out(db, run, RunDetail)


# ------------------------------------------------------------------ promotion

@router.post("/api/evaluation-configs/{config_id}/promote", response_model=EvaluationConfigOut)
def promote_config(config_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.CONFIG_PROMOTE)),
                   db: Session = Depends(get_db)):
    """Make a config the production config, only if it passed the gate dataset's thresholds."""
    return reg.promote(db, config_id, org_scope(ctx), ctx.user.id)
