"""How the API hands job ids to the worker.

ArqEnqueuer: real queue (Redis + arq). If Redis is unreachable the jobs stay 'queued' in Postgres
and the worker's recovery cron delivers them later, so nothing is lost.
InlineEnqueuer: runs jobs immediately in-process (tests and local scripts).
"""
import logging
import uuid
from collections.abc import Callable

log = logging.getLogger(__name__)


class ArqEnqueuer:
    def __init__(self, redis_url: str):
        self.redis_url = redis_url
        self._pool = None

    async def enqueue(self, job_ids: list[uuid.UUID], delay_s: int | None = None) -> bool:
        try:
            from arq import create_pool
            from arq.connections import RedisSettings

            if self._pool is None:
                self._pool = await create_pool(RedisSettings.from_dsn(self.redis_url))
            for jid in job_ids:
                await self._pool.enqueue_job("evaluate_job", str(jid), _defer_by=delay_s)
            return True
        except Exception as e:  # Redis down: Postgres still has the jobs; recovery cron will deliver them
            log.warning("enqueue failed, jobs stay queued for recovery: %s", e)
            self._pool = None
            return False


class InlineEnqueuer:
    def __init__(self, runner: Callable[[uuid.UUID], object]):
        self.runner = runner
        self.delivered: list[uuid.UUID] = []

    async def enqueue(self, job_ids: list[uuid.UUID], delay_s: int | None = None) -> bool:
        for jid in job_ids:
            self.delivered.append(jid)
            self.runner(jid)
        return True


_enqueuer: ArqEnqueuer | None = None


def get_enqueuer():
    global _enqueuer
    if _enqueuer is None:
        from app.core.config import get_settings
        _enqueuer = ArqEnqueuer(get_settings().redis_url)
    return _enqueuer
