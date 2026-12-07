"""Evaluation jobs: queue state lives in Postgres; Redis/arq only delivers job ids.

- Duplicate prevention: a partial unique index allows ONE queued/running job per idempotency key,
  and an already-evaluated (conversation, config) is skipped unless force=True.
- Claiming is an atomic UPDATE ... WHERE status='queued', so two workers can never run the same job.
- Retries: retryable failures (timeouts, 429, 5xx) go back to 'queued' with exponential backoff,
  up to max_attempts. Permanent failures fail immediately with the reason.
- Cancel: queued jobs cancel immediately; running jobs set cancel_requested and stop at the next stage.
- Recovery: running jobs whose heartbeat is stale (worker crashed) are put back in the queue.
"""
import uuid
from dataclasses import dataclass
from datetime import timedelta

from fastapi import HTTPException, status
from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.embeddings import Embedder
from app.core.config import get_settings
from app.db.base import utcnow
from app.evaluation.engine import Cancelled, EvaluationFailed, run_evaluation
from app.evaluation.providers import LLMProvider
from app.models import (ACTIVE_JOB_STATUSES, AuditLog, Evaluation, EvaluationBatch, EvaluationConfig, EvaluationJob,
                        JobStatus, Purpose)
from app.rag.vector_store import VectorStore

RETRY_BASE_S = 15


def idempotency_key(purpose: Purpose, conversation_id: uuid.UUID, config_id: uuid.UUID,
                    scope: uuid.UUID | None = None) -> str:
    return f"{purpose.value}:{conversation_id}:{config_id}:{scope or '-'}"


@dataclass
class EnqueueResult:
    jobs: list[EvaluationJob]
    skipped: list[dict]


def create_jobs(db: Session, *, org_id: uuid.UUID, config: EvaluationConfig, conversation_ids: list[uuid.UUID],
                purpose: Purpose, requested_by: uuid.UUID | None, force: bool = False,
                batch: EvaluationBatch | None = None, scope: uuid.UUID | None = None) -> EnqueueResult:
    jobs, skipped = [], []
    for cid in dict.fromkeys(conversation_ids):  # de-duplicate, keep order
        key = idempotency_key(purpose, cid, config.id, scope)
        active = db.scalar(select(EvaluationJob.id).where(EvaluationJob.idempotency_key == key,
                                                          EvaluationJob.status.in_(ACTIVE_JOB_STATUSES)))
        if active:
            skipped.append({"conversation_id": str(cid), "reason": "already queued or running", "job_id": str(active)})
            continue
        if not force and purpose == Purpose.PRODUCTION and db.scalar(select(exists().where(
                Evaluation.conversation_id == cid, Evaluation.config_id == config.id,
                Evaluation.purpose == Purpose.PRODUCTION))):
            skipped.append({"conversation_id": str(cid), "reason": "already evaluated with this config "
                                                                   "(use force=true to re-evaluate)"})
            continue
        job = EvaluationJob(org_id=org_id, conversation_id=cid, config_id=config.id, purpose=purpose,
                            idempotency_key=key, requested_by=requested_by, batch_id=batch.id if batch else None,
                            scope_id=scope,
                            max_attempts=get_settings().job_max_attempts)
        try:
            with db.begin_nested():   # the unique index is the final guard against a race
                db.add(job)
        except IntegrityError:
            skipped.append({"conversation_id": str(cid), "reason": "already queued or running"})
            continue
        jobs.append(job)
    if batch is not None:
        batch.total, batch.skipped = len(jobs), len(skipped)
    db.commit()
    return EnqueueResult(jobs, skipped)


@dataclass
class JobOutcome:
    status: str                       # succeeded | failed | cancelled | retry | skipped
    retry_in_s: int | None = None
    evaluation_id: uuid.UUID | None = None


def _claim(db: Session, job_id: uuid.UUID) -> bool:
    now = utcnow()
    res = db.execute(update(EvaluationJob)
                     .where(EvaluationJob.id == job_id, EvaluationJob.status == JobStatus.QUEUED,
                            EvaluationJob.cancel_requested.is_(False))
                     .values(status=JobStatus.RUNNING, attempts=EvaluationJob.attempts + 1, started_at=now,
                             heartbeat_at=now, next_run_at=None)
                     .execution_options(synchronize_session=False))
    db.commit()
    return res.rowcount == 1


def run_job(db: Session, job_id: uuid.UUID, *, store: VectorStore, embedder: Embedder,
            provider: LLMProvider | None = None) -> JobOutcome:
    if not _claim(db, job_id):
        job = db.get(EvaluationJob, job_id)
        if job is not None and job.status == JobStatus.QUEUED and job.cancel_requested:
            job.status, job.finished_at = JobStatus.CANCELLED, utcnow()
            db.commit()
            return JobOutcome("cancelled")
        return JobOutcome("skipped")  # someone else has it, or it is already finished
    job = db.get(EvaluationJob, job_id)
    db.refresh(job)

    def should_cancel() -> bool:
        return bool(db.scalar(select(EvaluationJob.cancel_requested).where(EvaluationJob.id == job_id)))

    def heartbeat() -> None:
        db.execute(update(EvaluationJob).where(EvaluationJob.id == job_id).values(heartbeat_at=utcnow())
                   .execution_options(synchronize_session=False))

    try:
        evaluation = run_evaluation(db, job=job, store=store, embedder=embedder, provider=provider,
                                    should_cancel=should_cancel, heartbeat=heartbeat)
    except Cancelled:
        db.rollback()
        job = db.get(EvaluationJob, job_id)
        job.status, job.finished_at, job.last_error = JobStatus.CANCELLED, utcnow(), "cancelled by user"
        db.commit()
        return JobOutcome("cancelled")
    except EvaluationFailed as e:
        db.rollback()
        job = db.get(EvaluationJob, job_id)
        job.last_error = f"[{e.kind}] {e}"[:2000]
        if e.retryable and job.attempts < job.max_attempts:
            delay = RETRY_BASE_S * 2 ** (job.attempts - 1)
            job.status, job.next_run_at = JobStatus.QUEUED, utcnow() + timedelta(seconds=delay)
            db.commit()
            return JobOutcome("retry", retry_in_s=delay)
        job.status, job.finished_at = JobStatus.FAILED, utcnow()
        db.commit()
        _after_finish(db, job)
        return JobOutcome("failed")

    job.status, job.finished_at, job.evaluation_id = JobStatus.SUCCEEDED, utcnow(), evaluation.id
    job.last_error = None
    db.commit()
    _after_finish(db, job)
    return JobOutcome("succeeded", evaluation_id=evaluation.id)


def _after_finish(db: Session, job: EvaluationJob) -> None:
    """When the last job of a regression run finishes, compute its metrics and gate result."""
    if job.purpose == Purpose.REGRESSION and job.scope_id:
        from app.services.regression import maybe_finalize
        maybe_finalize(db, job.scope_id)


def cancel_job(db: Session, job: EvaluationJob, actor_id: uuid.UUID) -> EvaluationJob:
    if job.status == JobStatus.QUEUED:
        job.status, job.cancel_requested, job.finished_at = JobStatus.CANCELLED, True, utcnow()
    elif job.status == JobStatus.RUNNING:
        job.cancel_requested = True  # the worker stops at the next stage boundary
    else:
        raise HTTPException(status.HTTP_409_CONFLICT, f"job is already {job.status.value}")
    db.add(AuditLog(actor_user_id=actor_id, org_id=job.org_id, action="evaluation_job.cancel",
                    detail={"job_id": str(job.id)}))
    db.commit()
    return job


def retry_job(db: Session, job: EvaluationJob, actor_id: uuid.UUID) -> EvaluationJob:
    if job.status not in (JobStatus.FAILED, JobStatus.CANCELLED):
        raise HTTPException(status.HTTP_409_CONFLICT, "only failed or cancelled jobs can be retried")
    clash = db.scalar(select(EvaluationJob.id).where(EvaluationJob.idempotency_key == job.idempotency_key,
                                                     EvaluationJob.status.in_(ACTIVE_JOB_STATUSES)))
    if clash:
        raise HTTPException(status.HTTP_409_CONFLICT, "another job for this conversation and config is active")
    job.status, job.cancel_requested, job.attempts = JobStatus.QUEUED, False, 0
    job.last_error, job.finished_at, job.next_run_at = None, None, None
    db.add(AuditLog(actor_user_id=actor_id, org_id=job.org_id, action="evaluation_job.retry",
                    detail={"job_id": str(job.id)}))
    db.commit()
    return job


def recover_jobs(db: Session) -> list[uuid.UUID]:
    """Called by the worker every minute. Returns job ids that must be (re)delivered to the queue:
    - running jobs with a stale heartbeat (worker crashed): back to queued, the attempt counts
    - queued jobs whose retry time has passed or that were never delivered (e.g. Redis was down)"""
    now = utcnow()
    stale_before = now - timedelta(seconds=get_settings().job_stale_after_s)
    for job in db.scalars(select(EvaluationJob).where(EvaluationJob.status == JobStatus.RUNNING,
                                                      EvaluationJob.heartbeat_at < stale_before)):
        if job.attempts >= job.max_attempts:
            job.status, job.finished_at = JobStatus.FAILED, now
            job.last_error = "[worker_lost] worker stopped responding; no attempts left"
        else:
            job.status, job.last_error = JobStatus.QUEUED, "[worker_lost] worker stopped responding; re-queued"
            job.next_run_at = now  # due immediately
    db.commit()
    due = db.scalars(select(EvaluationJob.id).where(
        EvaluationJob.status == JobStatus.QUEUED,
        (EvaluationJob.next_run_at.is_(None) & (EvaluationJob.created_at < now - timedelta(seconds=60))) |
        (EvaluationJob.next_run_at <= now)))
    return list(due)
