"""Comprehensive tests for CodeSentinel AI 2.0 Phase 1: Job Infrastructure Foundation."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from backend.app.core.exceptions import ConflictError, EntityValidationError, NotFoundError
from backend.app.handlers.base import JobContext, JobHandler
from backend.app.handlers.registry import JobHandlerRegistry, default_job_registry
from backend.app.handlers.system import SystemNoopJobHandler
from backend.app.models.base import Base, Repository
from backend.app.models.job import Job, JobStatus
from backend.app.services.job_service import JobService
from backend.app.workers.job_worker import JobWorker
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available


class FailingIdempotentHandler(JobHandler):
    job_type = "test.fail_sensitive"
    is_idempotent = True

    def execute(self, context: JobContext):
        raise RuntimeError(
            "Connection error to postgresql://admin:SuperSecret99!@db.internal:5432/prod "
            "with ghp_SecretTokenValue1234567890"
        )


class NonIdempotentFailingHandler(JobHandler):
    job_type = "test.fail_non_idempotent"
    is_idempotent = False

    def execute(self, context: JobContext):
        raise RuntimeError("Transient side-effect failure")


class CooperativeCancelHandler(JobHandler):
    job_type = "test.cancel_cooperative"
    is_idempotent = True

    def __init__(self, trigger_cancel_fn):
        self._trigger_cancel_fn = trigger_cancel_fn

    def execute(self, context: JobContext):
        context.update_progress(25.0, stage="phase_one")
        self._trigger_cancel_fn(context.job_id)
        # Next checkpoint detects cancellation and aborts cleanly
        context.update_progress(60.0, stage="phase_two")
        return {"should_never_reach": True}


class AsyncProgressHandler(JobHandler):
    job_type = "test.async_noop"
    is_idempotent = True

    async def execute(self, context: JobContext):
        context.update_progress(50.0, stage="async_work")
        return {"async_ok": True, "echo": context.payload.get("echo", "default")}


class PartialMutationBeforeCrashHandler(JobHandler):
    job_type = "test.partial_db_crash"
    is_idempotent = True

    def execute(self, context: JobContext):
        # Simulate partial uncommitted DB mutation before crashing
        context.db.add(
            Repository(
                id="orphan-should-rollback",
                name="should-not-persist",
                source_type="local",
                source_identifier="local:orphan",
            )
        )
        context.db.flush()
        raise ValueError("Simulated crash mid-handler")


def _build_registry(*extra_handlers: JobHandler) -> JobHandlerRegistry:
    reg = JobHandlerRegistry()
    reg.register(SystemNoopJobHandler())
    for h in extra_handlers:
        reg.register(h)
    return reg


def _create_repo(db, repo_id: str = "repo-test-1") -> Repository:
    repo = Repository(
        id=repo_id,
        name="sample-repo",
        source_type="github",
        source_url="https://github.com/octocat/Hello-World",
        source_identifier="github:octocat/hello-world",
    )
    db.add(repo)
    db.commit()
    return repo


# ---------------------------------------------------------------------------
# 1. Domain Creation, Retrieval, Listing, Pagination & Validation
# ---------------------------------------------------------------------------


def test_job_creation_initial_state_and_retrieval(test_db_session):
    repo = _create_repo(test_db_session, "repo-alpha")
    svc = JobService(test_db_session, registry=_build_registry())

    job = svc.create_job(
        job_type="system.noop",
        repository_id=repo.id,
        payload={"steps": 2, "message": "hello"},
        max_retries=2,
        is_idempotent=True,
        idempotency_key="req-alpha-1",
    )

    assert job.id
    assert job.job_type == "system.noop"
    assert job.status == JobStatus.QUEUED.value
    assert job.repository_id == repo.id
    assert job.payload_json == {"steps": 2, "message": "hello"}
    assert job.progress_percent == 0.0
    assert job.current_stage == "queued"
    assert job.retry_count == 0
    assert job.max_retries == 2
    assert job.is_idempotent is True
    assert job.cancel_requested is False
    assert job.created_at is not None
    assert job.updated_at is not None
    assert job.started_at is None
    assert job.completed_at is None

    fetched = svc.get_job(job.id)
    assert fetched.id == job.id
    assert fetched.idempotency_key == "req-alpha-1"


def test_job_creation_validation_failures(test_db_session):
    svc = JobService(test_db_session, registry=_build_registry())

    with pytest.raises(EntityValidationError, match="Unsupported or unregistered job_type"):
        svc.create_job(job_type="unknown.handler")

    with pytest.raises(NotFoundError, match="Repository"):
        svc.create_job(job_type="system.noop", repository_id="nonexistent-repo")

    with pytest.raises(EntityValidationError, match="steps"):
        svc.create_job(job_type="system.noop", payload={"steps": 999})

    with pytest.raises(EntityValidationError, match="max_retries"):
        svc.create_job(job_type="system.noop", max_retries=-1)


def test_job_listing_filtering_and_pagination(test_db_session):
    repo1 = _create_repo(test_db_session, "repo-1")
    repo2 = _create_repo(test_db_session, "repo-2")
    svc = JobService(test_db_session, registry=_build_registry())

    j1 = svc.create_job(job_type="system.noop", repository_id=repo1.id, payload={"message": "one"})
    j2 = svc.create_job(job_type="system.noop", repository_id=repo1.id, payload={"message": "two"})
    j3 = svc.create_job(job_type="system.noop", repository_id=repo2.id, payload={"message": "three"})

    svc.request_cancellation(j1.id)

    all_page1, total = svc.list_jobs(page=1, page_size=2)
    all_page2, total2 = svc.list_jobs(page=2, page_size=2)
    assert total == 3
    assert total2 == 3
    assert len(all_page1) == 2
    assert len(all_page2) == 1

    repo1_jobs, repo1_total = svc.list_jobs(repository_id=repo1.id)
    assert repo1_total == 2
    assert {j.id for j in repo1_jobs} == {j1.id, j2.id}

    cancelled_jobs, cancelled_total = svc.list_jobs(status=JobStatus.CANCELLED)
    assert cancelled_total == 1
    assert cancelled_jobs[0].id == j1.id

    queued_repo2, queued_repo2_total = svc.list_jobs(repository_id=repo2.id, status="queued")
    assert queued_repo2_total == 1
    assert queued_repo2[0].id == j3.id


# ---------------------------------------------------------------------------
# 2. Valid and Invalid Lifecycle Transitions
# ---------------------------------------------------------------------------


def test_valid_lifecycle_transitions(test_db_session):
    svc = JobService(test_db_session, registry=_build_registry())

    # queued -> running -> succeeded
    j1 = svc.create_job(job_type="system.noop")
    claimed = svc.claim_job(j1.id, "worker-1")
    assert claimed.status == JobStatus.RUNNING.value
    assert claimed.started_at is not None

    progressed = svc.update_progress(j1.id, 42.5, current_stage="parsing")
    assert progressed.progress_percent == 42.5
    assert progressed.current_stage == "parsing"

    done = svc.mark_succeeded(j1.id, result_json={"ok": True})
    assert done.status == JobStatus.SUCCEEDED.value
    assert done.progress_percent == 100.0
    assert done.completed_at is not None
    assert done.result_json == {"ok": True}

    # queued -> running -> failed
    j2 = svc.create_job(job_type="system.noop")
    svc.claim_job(j2.id, "worker-1")
    failed = svc.record_failure(j2.id, "Boom")
    assert failed.status == JobStatus.FAILED.value
    assert failed.completed_at is not None

    # running -> cancelled
    j3 = svc.create_job(job_type="system.noop")
    svc.claim_job(j3.id, "worker-1")
    cancelled = svc.finalize_cancellation(j3.id, reason="Aborted")
    assert cancelled.status == JobStatus.CANCELLED.value
    assert cancelled.cancel_requested is True


def test_invalid_lifecycle_transitions_rejected(test_db_session):
    svc = JobService(test_db_session, registry=_build_registry())

    # Queued cannot jump directly to succeeded or failed
    j_queued = svc.create_job(job_type="system.noop")
    with pytest.raises(ConflictError, match="Invalid job state transition"):
        svc.mark_succeeded(j_queued.id)
    with pytest.raises(ConflictError, match="Invalid job state transition"):
        svc.record_failure(j_queued.id, "Cannot fail queued job")

    # Succeeded is strictly terminal
    svc.claim_job(j_queued.id, "w-1")
    svc.mark_succeeded(j_queued.id)
    for bad_target in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.FAILED, JobStatus.CANCELLED):
        with pytest.raises(ConflictError):
            svc.transition_status(j_queued.id, bad_target)

    # Failed is strictly terminal
    j_failed = svc.create_job(job_type="system.noop")
    svc.claim_job(j_failed.id, "w-1")
    svc.record_failure(j_failed.id, "Crash")
    for bad_target in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.SUCCEEDED, JobStatus.CANCELLED):
        with pytest.raises(ConflictError):
            svc.transition_status(j_failed.id, bad_target)

    # Cancelled is strictly terminal
    j_cancelled = svc.create_job(job_type="system.noop")
    svc.request_cancellation(j_cancelled.id)
    for bad_target in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.SUCCEEDED, JobStatus.FAILED):
        with pytest.raises(ConflictError):
            svc.transition_status(j_cancelled.id, bad_target)


def test_progress_validation_bounds_and_status_guard(test_db_session):
    svc = JobService(test_db_session, registry=_build_registry())
    job = svc.create_job(job_type="system.noop")

    with pytest.raises(ConflictError):
        svc.update_progress(job.id, 10.0)

    svc.claim_job(job.id, "w-1")
    with pytest.raises(EntityValidationError, match="between 0.0 and 100.0"):
        svc.update_progress(job.id, -5.0)
    with pytest.raises(EntityValidationError, match="between 0.0 and 100.0"):
        svc.update_progress(job.id, 120.0)


# ---------------------------------------------------------------------------
# 3. Worker Execution, Retries, Sanitization, Cancellation & Recovery
# ---------------------------------------------------------------------------


def test_worker_executes_sync_and_async_handlers(test_db_session):
    reg = _build_registry(AsyncProgressHandler())
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=test_db_session.get_bind())
    svc = JobService(test_db_session, registry=reg)

    j_sync = svc.create_job(job_type="system.noop", payload={"steps": 3, "message": "sync-run"})
    j_async = svc.create_job(job_type="test.async_noop", payload={"echo": "pong"})
    sync_id, async_id = j_sync.id, j_async.id

    worker = JobWorker(session_factory=SessionFactory, registry=reg, worker_id="worker-sync-async")
    processed = worker.run_pending()

    assert len(processed) == 2
    assert all(p.status == JobStatus.SUCCEEDED.value for p in processed)

    test_db_session.expire_all()
    res_sync = svc.get_job(sync_id)
    assert res_sync.status == JobStatus.SUCCEEDED.value
    assert res_sync.progress_percent == 100.0
    assert res_sync.result_json == {
        "status": "verified",
        "steps_executed": 3,
        "message": "sync-run",
        "repository_id": None,
    }

    res_async = svc.get_job(async_id)
    assert res_async.status == JobStatus.SUCCEEDED.value
    assert res_async.result_json == {"async_ok": True, "echo": "pong"}


def test_worker_exception_sanitizes_secrets_and_rolls_back_partial_state(test_db_session):
    reg = _build_registry(FailingIdempotentHandler(), PartialMutationBeforeCrashHandler())
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=test_db_session.get_bind())
    svc = JobService(test_db_session, registry=reg)

    j_secret = svc.create_job(job_type="test.fail_sensitive", max_retries=0)
    j_crash = svc.create_job(job_type="test.partial_db_crash", max_retries=0)
    secret_id, crash_id = j_secret.id, j_crash.id

    worker = JobWorker(session_factory=SessionFactory, registry=reg, worker_id="worker-err")
    worker.run_pending()

    test_db_session.expire_all()
    failed_secret = svc.get_job(secret_id)
    assert failed_secret.status == JobStatus.FAILED.value
    assert failed_secret.error_code == "HANDLER_EXECUTION_ERROR"
    assert "SuperSecret99!" not in (failed_secret.error_summary or "")
    assert "ghp_SecretTokenValue1234567890" not in (failed_secret.error_summary or "")
    assert "******" in (failed_secret.error_summary or "")

    failed_crash = svc.get_job(crash_id)
    assert failed_crash.status == JobStatus.FAILED.value
    # Partial repository mutation must have been rolled back
    assert test_db_session.get(Repository, "orphan-should-rollback") is None


def test_retry_behavior_idempotent_vs_non_idempotent(test_db_session):
    reg = _build_registry(FailingIdempotentHandler(), NonIdempotentFailingHandler())
    svc = JobService(test_db_session, registry=reg)
    worker = JobWorker(session_factory=lambda: test_db_session, registry=reg, worker_id="worker-retry")

    # Idempotent job with max_retries=2 retries twice, then fails permanently on 3rd attempt
    j_idem = svc.create_job(job_type="test.fail_sensitive", max_retries=2, is_idempotent=True)

    run1 = worker.run_once()
    assert run1.id == j_idem.id
    assert run1.status == JobStatus.QUEUED.value
    assert run1.retry_count == 1
    assert run1.current_stage == "retry_queued"

    run2 = worker.run_once()
    assert run2.status == JobStatus.QUEUED.value
    assert run2.retry_count == 2

    run3 = worker.run_once()
    assert run3.status == JobStatus.FAILED.value
    assert run3.retry_count == 2
    assert run3.completed_at is not None

    # Non-idempotent handler MUST NEVER automatically retry even if caller requested max_retries=3
    j_non_idem = svc.create_job(job_type="test.fail_non_idempotent", max_retries=3, is_idempotent=True)
    assert j_non_idem.is_idempotent is False

    res_non_idem = worker.run_once()
    assert res_non_idem.status == JobStatus.FAILED.value
    assert res_non_idem.retry_count == 0


def test_cooperative_cancellation_and_late_completion_protection(test_db_session):
    svc = JobService(test_db_session, registry=_build_registry())

    def trigger_cancel(jid: str) -> None:
        svc.request_cancellation(jid, reason="User requested stop")

    reg = _build_registry(CooperativeCancelHandler(trigger_cancel))
    svc_with_reg = JobService(test_db_session, registry=reg)
    job = svc_with_reg.create_job(job_type="test.cancel_cooperative")

    worker = JobWorker(session_factory=lambda: test_db_session, registry=reg, worker_id="worker-cancel")
    finished = worker.run_once()

    assert finished.status == JobStatus.CANCELLED.value
    assert finished.cancel_requested is True
    assert finished.result_json is None

    # Late mark_succeeded on cancel_requested running job must finalize cancelled, never succeeded
    j2 = svc.create_job(job_type="system.noop")
    svc.claim_job(j2.id, "worker-2")
    svc.request_cancellation(j2.id, reason="Stop before finish")
    final_j2 = svc.mark_succeeded(j2.id, result_json={"late": True})
    assert final_j2.status == JobStatus.CANCELLED.value
    assert final_j2.result_json is None


def test_unregistered_handler_fails_cleanly_without_retry(test_db_session):
    # Persist a job directly referencing a handler removed before worker execution
    reg = _build_registry()
    svc = JobService(test_db_session, registry=reg)
    job = svc.create_job(job_type="system.noop", max_retries=2)
    reg.unregister("system.noop")

    worker = JobWorker(session_factory=lambda: test_db_session, registry=reg, worker_id="worker-missing")
    result = worker.run_once()
    assert result.status == JobStatus.FAILED.value
    assert result.error_code == "HANDLER_NOT_FOUND"
    assert result.retry_count == 0


def test_stale_interrupted_job_recovery(test_db_session):
    svc = JobService(test_db_session, registry=_build_registry())
    stale_time = datetime.now(timezone.utc) - timedelta(minutes=20)

    # 1. Stale idempotent job with retries left -> requeued
    j_retry = svc.create_job(job_type="system.noop", max_retries=1, is_idempotent=True)
    svc.claim_job(j_retry.id, "dead-worker-1")
    test_db_session.get(Job, j_retry.id).heartbeat_at = stale_time

    # 2. Stale non-idempotent job -> marked failed
    j_fail = svc.create_job(job_type="system.noop", max_retries=2, is_idempotent=False)
    svc.claim_job(j_fail.id, "dead-worker-2")
    test_db_session.get(Job, j_fail.id).heartbeat_at = stale_time

    # 3. Stale job with cancel_requested -> finalized cancelled
    j_canc = svc.create_job(job_type="system.noop", max_retries=2, is_idempotent=True)
    svc.claim_job(j_canc.id, "dead-worker-3")
    svc.request_cancellation(j_canc.id)
    test_db_session.get(Job, j_canc.id).heartbeat_at = stale_time

    # 4. Healthy active job -> untouched
    j_healthy = svc.create_job(job_type="system.noop")
    svc.claim_job(j_healthy.id, "live-worker-1")
    test_db_session.commit()

    counts = svc.recover_stale_jobs(stale_after_seconds=60)
    assert counts == {"cancelled": 1, "requeued": 1, "failed": 1}

    assert svc.get_job(j_retry.id).status == JobStatus.QUEUED.value
    assert svc.get_job(j_retry.id).retry_count == 1
    assert svc.get_job(j_fail.id).status == JobStatus.FAILED.value
    assert svc.get_job(j_fail.id).error_code == "EXECUTION_INTERRUPTED"
    assert svc.get_job(j_canc.id).status == JobStatus.CANCELLED.value
    assert svc.get_job(j_healthy.id).status == JobStatus.RUNNING.value


# ---------------------------------------------------------------------------
# 4. Concurrent Claiming & Duplicate Execution Prevention
# ---------------------------------------------------------------------------


def test_concurrent_workers_prevent_duplicate_execution(tmp_path: Path):
    db_file = tmp_path / "concurrent_jobs.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with SessionFactory() as db:
        svc = JobService(db, registry=_build_registry())
        job = svc.create_job(job_type="system.noop", payload={"steps": 2, "message": "race"})
        job_id = job.id

    def worker_claim_and_run(idx: int):
        worker = JobWorker(
            session_factory=SessionFactory,
            registry=_build_registry(),
            worker_id=f"concurrent-worker-{idx}",
        )
        res = worker.run_once()
        return res.id if res else None

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(worker_claim_and_run, range(4)))

    claimed_ids = [o for o in outcomes if o is not None]
    assert claimed_ids == [job_id]

    with SessionFactory() as db:
        final_job = JobService(db).get_job(job_id)
        assert final_job.status == JobStatus.SUCCEEDED.value
    engine.dispose()


# ---------------------------------------------------------------------------
# 5. API Endpoints & Schema Validation Tests
# ---------------------------------------------------------------------------


def test_jobs_api_full_flow_and_validation(test_client_with_db, test_db_session):
    repo = _create_repo(test_db_session, "repo-api-1")

    # Reject raw source blobs in payload
    bad_payload_resp = test_client_with_db.post(
        "/api/v1/jobs",
        json={
            "job_type": "system.noop",
            "payload": {"nested": {"source_content": "print('secret')"}},
        },
    )
    assert bad_payload_resp.status_code == 422

    # Reject oversized payload (> 64 KB)
    oversized_resp = test_client_with_db.post(
        "/api/v1/jobs",
        json={
            "job_type": "system.noop",
            "payload": {"message": "x" * 70000},
        },
    )
    assert oversized_resp.status_code == 422

    # Reject unregistered handler
    unknown_type_resp = test_client_with_db.post(
        "/api/v1/jobs",
        json={"job_type": "does.not.exist"},
    )
    assert unknown_type_resp.status_code == 422

    # Create valid job
    create_resp = test_client_with_db.post(
        "/api/v1/jobs",
        json={
            "job_type": "system.noop",
            "repository_id": repo.id,
            "payload": {"steps": 2, "message": "api-test"},
            "max_retries": 1,
            "idempotency_key": "api-idem-1",
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    job_id = created["id"]
    assert created["status"] == "queued"
    assert created["repository_id"] == repo.id

    # Duplicate idempotency_key rejected with 409 CONFLICT
    dup_resp = test_client_with_db.post(
        "/api/v1/jobs",
        json={
            "job_type": "system.noop",
            "idempotency_key": "api-idem-1",
        },
    )
    assert dup_resp.status_code == 409

    # Get details & status endpoint
    detail_resp = test_client_with_db.get(f"/api/v1/jobs/{job_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["id"] == job_id

    status_resp = test_client_with_db.get(f"/api/v1/jobs/{job_id}/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["status"] == "queued"
    assert status_resp.json()["progress_percent"] == 0.0

    # List endpoint with filtering
    list_resp = test_client_with_db.get(
        f"/api/v1/jobs?repository_id={repo.id}&status=queued&page=1&page_size=10"
    )
    assert list_resp.status_code == 200
    list_data = list_resp.json()
    assert list_data["total"] == 1
    assert list_data["items"][0]["id"] == job_id

    # Cancel queued job -> cancelled immediately
    cancel_resp = test_client_with_db.post(
        f"/api/v1/jobs/{job_id}/cancel",
        json={"reason": "No longer needed"},
    )
    assert cancel_resp.status_code == 200
    cancelled = cancel_resp.json()
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancel_requested"] is True
    assert cancelled["error_summary"] == "No longer needed"

    # Re-cancelling terminal job rejected with 409
    recancel_resp = test_client_with_db.post(f"/api/v1/jobs/{job_id}/cancel")
    assert recancel_resp.status_code == 409

    # Missing job returns 404
    missing_resp = test_client_with_db.get("/api/v1/jobs/nonexistent-id/status")
    assert missing_resp.status_code == 404


# ---------------------------------------------------------------------------
# 6. Alembic Migration & Live PostgreSQL Integration
# ---------------------------------------------------------------------------


def test_alembic_upgrade_creates_jobs_table_and_indexes(tmp_path: Path):
    db_file = tmp_path / "alembic_jobs_verify.db"
    alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file}")

    command.upgrade(cfg, "head")

    engine = create_engine(f"sqlite:///{db_file}")
    insp = inspect(engine)
    assert "jobs" in insp.get_table_names()

    index_names = {idx["name"] for idx in insp.get_indexes("jobs")}
    assert {
        "ix_jobs_status_created",
        "ix_jobs_repository_id",
        "ix_jobs_job_type",
        "ix_jobs_status_heartbeat",
        "ix_jobs_repo_type_status",
    }.issubset(index_names)

    command.downgrade(cfg, "0009_phase8")
    insp_after = inspect(engine)
    assert "jobs" not in insp_after.get_table_names()
    engine.dispose()


@pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)
def test_live_postgresql_job_persistence_and_skip_locked():
    engine = create_engine(POSTGRES_TEST_URL, pool_pre_ping=True)
    SessionLocalPg = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    job_id = str(uuid.uuid4())

    with SessionLocalPg() as db:
        svc = JobService(db, registry=_build_registry())
        created = svc.create_job(
            job_type="system.noop",
            payload={"steps": 1, "message": "pg-test"},
            idempotency_key=f"pg-idem-{job_id}",
        )
        claimed = svc.claim_next_job("pg-worker-1", job_types=["system.noop"])
        assert claimed is not None
        assert claimed.status == JobStatus.RUNNING.value
        svc.mark_succeeded(claimed.id, result_json={"pg": True})
        db.delete(svc.get_job(created.id))
        db.commit()
    engine.dispose()
