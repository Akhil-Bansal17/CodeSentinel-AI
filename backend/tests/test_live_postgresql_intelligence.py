"""Live PostgreSQL 16 concurrency, locking, retry, cancellation, and recovery tests for Phase 4 Intelligence."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import threading
import time
from typing import Any, Dict, List, Optional
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend.app.core.exceptions import ConflictError
from backend.app.handlers.base import JobContext, JobHandler
from backend.app.handlers.registry import JobHandlerRegistry
from backend.app.models import (
    IntelligenceRunStatus,
    IntelligenceStepStatus,
    Job,
    Repository,
    RepositoryIntelligenceRun,
    RepositorySnapshot,
)
from backend.app.services.intelligence.orchestrator import IntelligenceOrchestratorService
from backend.app.workers.job_worker import JobWorker
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available

pytestmark = pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)


class _PgEngineStub(JobHandler):
    def __init__(self, job_type: str, result_key: str, *, fail_once: bool = False, barrier: Optional[threading.Barrier] = None):
        self.job_type = job_type
        self.is_idempotent = True
        self.requires_repository = True
        self._result_key = result_key
        self._fail_once = fail_once
        self._barrier = barrier
        self.lock = threading.Lock()
        self.calls = 0

    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        with self.lock:
            self.calls += 1
            call_num = self.calls
        context.update_progress(40.0, stage="pg_running")
        if self._barrier is not None:
            try:
                self._barrier.wait(timeout=3.0)
            except threading.BrokenBarrierError:
                pass
        context.check_cancelled()
        if self._fail_once and call_num == 1:
            raise RuntimeError(f"PG simulated failure on {self.job_type}")
        return {
            self._result_key: f"pg-res-{self.job_type}-{call_num}",
            "snapshot_id": context.payload.get("snapshot_id"),
            "repository_id": context.repository_id,
        }


@pytest.fixture
def pg_intel_session_factory():
    engine = create_engine(POSTGRES_TEST_URL, pool_pre_ping=True, pool_size=12, max_overflow=12)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    created_repo_ids: List[str] = []
    yield SessionFactory, created_repo_ids

    with SessionFactory() as db:
        for rid in created_repo_ids:
            repo = db.get(Repository, rid)
            if repo is not None:
                db.delete(repo)
        db.commit()
    engine.dispose()


def _seed_pg_repo(SessionFactory, created_repo_ids: List[str]):
    with SessionFactory() as db:
        repo = Repository(
            id=str(uuid.uuid4()),
            name=f"pg-intel-{uuid.uuid4().hex[:6]}",
            source_type="local",
            source_identifier=f"/workspace/pg-intel-{uuid.uuid4().hex[:6]}",
            status="completed",
        )
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            status="completed",
            branch="main",
            commit_sha="pg1234",
            started_at=datetime.now(timezone.utc),
            completed_at=datetime.now(timezone.utc),
            file_count=3,
            source_file_count=3,
            total_lines_of_code=90,
        )
        db.add(repo)
        db.add(snap)
        db.commit()
        created_repo_ids.append(repo.id)
        return repo.id, snap.id


def test_pg_concurrent_intelligence_run_creation_dedup_prevents_duplicates(pg_intel_session_factory):
    SessionFactory, created_repo_ids = pg_intel_session_factory
    repo_id, _ = _seed_pg_repo(SessionFactory, created_repo_ids)

    reg = JobHandlerRegistry()
    for cap, key in (
        ("analysis.static", "analysis_run_id"),
        ("dependency.scan", "dependency_run_id"),
        ("architecture.analyze", "architecture_run_id"),
        ("search.index", "index_run_id"),
        ("health.assess", "assessment_id"),
    ):
        reg.register(_PgEngineStub(cap, key))

    barrier = threading.Barrier(4, timeout=5.0)

    def submit_attempt(_idx: int) -> str:
        barrier.wait()
        with SessionFactory() as db:
            try:
                run = IntelligenceOrchestratorService(db, registry=reg).create_intelligence_run(repo_id)
                return f"CREATED:{run.id}"
            except ConflictError:
                return "CONFLICT"

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(submit_attempt, range(4)))

    created = [o for o in outcomes if o.startswith("CREATED:")]
    conflicts = [o for o in outcomes if o == "CONFLICT"]
    assert len(created) == 1
    assert len(conflicts) == 3


def test_pg_parallel_workers_partial_failure_retry_and_stage_c_single_scheduling(pg_intel_session_factory):
    SessionFactory, created_repo_ids = pg_intel_session_factory
    repo_id, _ = _seed_pg_repo(SessionFactory, created_repo_ids)

    stage_b_barrier = threading.Barrier(3, timeout=5.0)
    static_stub = _PgEngineStub("analysis.static", "analysis_run_id", barrier=stage_b_barrier)
    dep_stub = _PgEngineStub("dependency.scan", "dependency_run_id", barrier=stage_b_barrier)
    arch_stub = _PgEngineStub("architecture.analyze", "architecture_run_id", fail_once=True, barrier=stage_b_barrier)
    search_stub = _PgEngineStub("search.index", "index_run_id")
    health_stub = _PgEngineStub("health.assess", "assessment_id")

    reg = JobHandlerRegistry()
    for stub in (static_stub, dep_stub, arch_stub, search_stub, health_stub):
        reg.register(stub)

    with SessionFactory() as db:
        run = IntelligenceOrchestratorService(db, registry=reg).create_intelligence_run(repo_id)
        run_id = run.id

    def drain_worker(idx: int):
        w = JobWorker(
            session_factory=SessionFactory,
            registry=reg,
            worker_id=f"pg-intel-w-{idx}",
            heartbeat_interval_seconds=0.05,
        )
        return [j.id for j in w.run_pending(max_jobs=10)]

    # 3 concurrent workers run Stage B simultaneously and contend on parent run update when finishing
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(drain_worker, range(3)))

    # Drain any newly unlocked Stage C jobs (e.g., health.assess)
    drain_worker(99)

    with SessionFactory() as db:
        partial = IntelligenceOrchestratorService(db, registry=reg).get_run(run_id)
        assert partial.status == IntelligenceRunStatus.PARTIALLY_SUCCEEDED.value
        assert partial.progress_percent == 80.0
        steps = {s.capability: s for s in partial.steps}
        assert steps["architecture.analyze"].status == IntelligenceStepStatus.FAILED.value
        assert steps["health.assess"].status == IntelligenceStepStatus.SUCCEEDED.value
        # Only 1 health.assess child job created despite simultaneous Stage B finishes
        assert health_stub.calls == 1

        # Retry ONLY failed architecture.analyze
        retried = IntelligenceOrchestratorService(db, registry=reg).retry_failed_steps(run_id)
        assert retried.status == IntelligenceRunStatus.RUNNING.value

    drain_worker(100)

    with SessionFactory() as db:
        done = IntelligenceOrchestratorService(db, registry=reg).get_run(run_id)
        assert done.status == IntelligenceRunStatus.SUCCEEDED.value
        assert done.progress_percent == 100.0
        assert static_stub.calls == 1
        assert dep_stub.calls == 1
        assert search_stub.calls == 1
        assert health_stub.calls == 1
        assert arch_stub.calls == 2
