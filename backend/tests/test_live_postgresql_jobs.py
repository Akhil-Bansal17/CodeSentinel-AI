"""Live PostgreSQL concurrency, locking, heartbeat, recovery, and restart tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import time
from typing import Any, Dict, Optional
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend.app.handlers.base import JobContext, JobHandler
from backend.app.handlers.registry import JobHandlerRegistry
from backend.app.handlers.system import SystemNoopJobHandler
from backend.app.models.job import Job, JobStatus
from backend.app.services.job_service import JobService
from backend.app.workers.job_worker import JobWorker
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available

pytestmark = pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)


class PgSlowHandler(JobHandler):
    job_type = "pg.slow_heartbeat"
    is_idempotent = True

    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        context.update_progress(25.0, stage="working")
        time.sleep(0.3)
        context.check_cancelled()
        context.update_progress(85.0, stage="finishing")
        return {"pg_slow": True}


class PgFailingRollbackHandler(JobHandler):
    job_type = "pg.fail_rollback"
    is_idempotent = True

    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        # Force an error after writing to session without committing
        job = context.db.get(Job, context.job_id)
        if job:
            job.current_stage = "dirty_uncommitted"
        raise RuntimeError("pg-simulated-error token=ghp_LivePgSecretToken123456")


class PgCancellableHandler(JobHandler):
    job_type = "pg.cancel_midway"
    is_idempotent = True

    def __init__(self, SessionFactory):
        self._SessionFactory = SessionFactory

    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        context.update_progress(20.0, stage="before_cancel")
        with self._SessionFactory() as ext_db:
            JobService(ext_db).request_cancellation(context.job_id, reason="PG cancel test")
        time.sleep(0.05)
        context.check_cancelled()
        return {"unreachable": True}


@pytest.fixture
def pg_session_factory():
    engine = create_engine(POSTGRES_TEST_URL, pool_pre_ping=True, pool_size=10, max_overflow=10)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    yield SessionFactory
    # Clean up any leftover test jobs created with test prefixes
    with SessionFactory() as db:
        for j in db.scalars(select(Job).where(Job.job_type.in_(["system.noop", "pg.slow_heartbeat", "pg.fail_rollback", "pg.cancel_midway"]))).all():
            db.delete(j)
        db.commit()
    engine.dispose()


def test_pg_concurrent_workers_skip_locked_no_duplicates(pg_session_factory):
    reg = JobHandlerRegistry()
    reg.register(SystemNoopJobHandler())

    created_ids = []
    with pg_session_factory() as db:
        svc = JobService(db, registry=reg)
        for idx in range(8):
            job = svc.create_job(
                job_type="system.noop",
                payload={"steps": 2, "message": f"pg-concurrent-{idx}"},
                idempotency_key=f"pg-conc-{uuid.uuid4()}",
            )
            created_ids.append(job.id)

    def run_worker_drain(worker_num: int):
        worker = JobWorker(
            session_factory=pg_session_factory,
            registry=reg,
            worker_id=f"pg-conc-worker-{worker_num}",
            job_types=["system.noop"],
            heartbeat_interval_seconds=0.1,
        )
        return [j.id for j in worker.run_pending(max_jobs=10)]

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run_worker_drain, range(4)))

    all_claimed = [jid for sub in results for jid in sub]
    # Every created job was claimed strictly once with zero duplicate claims
    for jid in created_ids:
        assert all_claimed.count(jid) == 1

    with pg_session_factory() as db:
        for jid in created_ids:
            job = JobService(db).get_job(jid)
            assert job.status == JobStatus.SUCCEEDED.value


def test_pg_heartbeat_rollback_retry_cancel_recovery_and_restart(pg_session_factory):
    reg = JobHandlerRegistry()
    reg.register(SystemNoopJobHandler())
    reg.register(PgSlowHandler())
    reg.register(PgFailingRollbackHandler())
    reg.register(PgCancellableHandler(pg_session_factory))

    with pg_session_factory() as db:
        svc = JobService(db, registry=reg)
        slow_job = svc.create_job(job_type="pg.slow_heartbeat", idempotency_key=f"pg-hb-{uuid.uuid4()}")
        fail_job = svc.create_job(
            job_type="pg.fail_rollback",
            max_retries=1,
            is_idempotent=True,
            idempotency_key=f"pg-fail-{uuid.uuid4()}",
        )
        cancel_job = svc.create_job(job_type="pg.cancel_midway", idempotency_key=f"pg-canc-{uuid.uuid4()}")
        slow_id, fail_id, cancel_id = slow_job.id, fail_job.id, cancel_job.id

    worker = JobWorker(
        session_factory=pg_session_factory,
        registry=reg,
        worker_id="pg-lifecycle-worker",
        heartbeat_interval_seconds=0.05,
    )

    # 1. Slow job succeeds with live heartbeats
    done_slow = worker.run_once()
    assert done_slow.id == slow_id
    assert done_slow.status == JobStatus.SUCCEEDED.value
    assert done_slow.heartbeat_at > done_slow.started_at
    assert worker.heartbeats_sent >= 2

    # 2. First fail triggers idempotent retry (requeued, secret masked, rollback clean)
    retry_1 = worker.run_once()
    assert retry_1.id == fail_id
    assert retry_1.status == JobStatus.QUEUED.value
    assert retry_1.retry_count == 1
    assert retry_1.current_stage != "dirty_uncommitted"
    assert "ghp_LivePgSecretToken123456" not in (retry_1.error_summary or "")

    # Re-run retries exhausted fail_job (still earlier created_at in FIFO queue) -> permanently failed
    failed_final = worker.run_once()
    assert failed_final.id == fail_id
    assert failed_final.status == JobStatus.FAILED.value
    assert failed_final.retry_count == 1

    # Next FIFO job runs cancel_job -> cancelled cooperatively
    cancelled = worker.run_once()
    assert cancelled.id == cancel_id
    assert cancelled.status == JobStatus.CANCELLED.value

    # 3. Stale recovery + fresh worker restart simulation (new engine + SessionFactory)
    with pg_session_factory() as db:
        svc = JobService(db, registry=reg)
        interrupted = svc.create_job(
            job_type="system.noop",
            max_retries=1,
            is_idempotent=True,
            idempotency_key=f"pg-stale-{uuid.uuid4()}",
        )
        svc.claim_job(interrupted.id, "crashed-worker")
        db_row = db.get(Job, interrupted.id)
        db_row.heartbeat_at = datetime.now(timezone.utc) - timedelta(minutes=15)
        db.commit()
        interrupted_id = interrupted.id

    # Simulate fresh worker process reconnecting with brand new engine
    restarted_engine = create_engine(POSTGRES_TEST_URL, pool_pre_ping=True)
    RestartedSessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=restarted_engine)
    restarted_worker = JobWorker(
        session_factory=RestartedSessionFactory,
        registry=reg,
        worker_id="pg-restarted-worker",
        stale_after_seconds=60,
    )
    recovery_counts = restarted_worker.recover_interrupted_jobs()
    assert recovery_counts["requeued"] >= 1

    recovered_done = restarted_worker.run_once()
    assert recovered_done is not None
    assert recovered_done.id == interrupted_id
    assert recovered_done.status == JobStatus.SUCCEEDED.value
    restarted_engine.dispose()
