"""Background worker:  arq app.workers.arq_worker.WorkerSettings

evaluate_job  : runs one evaluation job (the blocking pipeline runs in a thread).
recover       : every minute, re-queues crashed/undelivered/due-for-retry jobs.
"""
import asyncio
import logging
import uuid

from arq import cron
from arq.connections import RedisSettings

from app.ai.embeddings import get_embedder
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.rag.vector_store import get_vector_store
from app.services.jobs import recover_jobs, run_job

log = logging.getLogger("worker")


def _run(job_id: str):
    with SessionLocal() as db:
        return run_job(db, uuid.UUID(job_id), store=get_vector_store(), embedder=get_embedder())


async def evaluate_job(ctx, job_id: str):
    outcome = await asyncio.to_thread(_run, job_id)
    log.info("job %s -> %s", job_id, outcome.status)
    if outcome.status == "retry":
        await ctx["redis"].enqueue_job("evaluate_job", job_id, _defer_by=outcome.retry_in_s)
    return outcome.status


def _recover():
    with SessionLocal() as db:
        return recover_jobs(db)


async def recover(ctx):
    ids = await asyncio.to_thread(_recover)
    for jid in ids:
        await ctx["redis"].enqueue_job("evaluate_job", str(jid))
    if ids:
        log.info("recovery re-queued %d job(s)", len(ids))


class WorkerSettings:
    functions = [evaluate_job]
    cron_jobs = [cron(recover, second=0)]  # every minute
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4          # parallel evaluations per worker (keeps free-tier rate limits in check)
    job_timeout = 600     # above the longest model call incl. retries
