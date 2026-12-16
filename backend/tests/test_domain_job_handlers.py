"""Tests for CodeSentinel AI 2.0 Phase 2: Domain Handlers, Heartbeats, Worker Entrypoint & Async APIs."""

from pathlib import Path
import threading
import time
from typing import Any, Dict, Optional

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import yaml

from backend.app.core.config import settings
from backend.app.core.exceptions import EntityValidationError, NotFoundError
from backend.app.handlers import default_job_registry, register_default_handlers
from backend.app.handlers.base import JobContext, JobHandler
from backend.app.handlers.registry import JobHandlerRegistry
from backend.app.models.job import Job, JobStatus
from backend.app.services.job_service import JobService
from backend.app.workers.job_worker import JobWorker
from backend.app.workers.main import build_arg_parser, run_worker


class SlowHeartbeatTestHandler(JobHandler):
    job_type = "test.slow_heartbeat"
    is_idempotent = True

    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        context.update_progress(20.0, stage="slow_stage_start")
        time.sleep(0.28)
        context.update_progress(80.0, stage="slow_stage_end")
        return {"elapsed_verified": True}


def _create_sample_project_dir(root: Path) -> Path:
    repo_dir = root / "sample-project"
    src_dir = repo_dir / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "helper.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    (src_dir / "app.py").write_text(
        "from src.helper import add\n\ndef run(user_input: str) -> int:\n    eval(user_input)\n    return add(1, 2)\n",
        encoding="utf-8",
    )
    (repo_dir / "requirements.txt").write_text("requests==2.25.0\n", encoding="utf-8")
    return repo_dir


# ---------------------------------------------------------------------------
# 1. Domain Handler Registration & Validation Tests
# ---------------------------------------------------------------------------


def test_default_registry_contains_all_phase2_domain_handlers():
    register_default_handlers(default_job_registry)
    registered = set(default_job_registry.list_job_types())
    assert {
        "system.noop",
        "repository.ingest",
        "analysis.static",
        "dependency.scan",
        "architecture.analyze",
        "search.index",
        "health.assess",
    }.issubset(registered)


def test_domain_handler_payload_validation_and_missing_repo(test_db_session):
    svc = JobService(test_db_session, registry=default_job_registry)

    # Repo-required types must reject missing repository_id
    for jt in (
        "analysis.static",
        "dependency.scan",
        "architecture.analyze",
        "search.index",
        "health.assess",
    ):
        with pytest.raises(EntityValidationError, match="requires a 'repository_id'"):
            svc.create_job(job_type=jt, repository_id=None)

    # Missing repo in DB must raise NotFoundError
    with pytest.raises(NotFoundError, match="Repository"):
        svc.create_job(job_type="analysis.static", repository_id="missing-repo-id")

    # repository.ingest validation checks
    with pytest.raises(EntityValidationError, match="source_url is required"):
        svc.create_job(job_type="repository.ingest", payload={"source_type": "github"})

    with pytest.raises(EntityValidationError, match="local_path is required"):
        svc.create_job(job_type="repository.ingest", payload={"source_type": "local"})

    from backend.app.models.base import Repository

    repo = Repository(
        id="arch-val-repo",
        name="arch-val",
        source_type="github",
        source_url="https://github.com/octocat/Hello-World",
        source_identifier="github:octocat/hello-world",
    )
    test_db_session.add(repo)
    test_db_session.commit()

    with pytest.raises(EntityValidationError, match="Invalid policy_json"):
        svc.create_job(
            job_type="architecture.analyze",
            repository_id=repo.id,
            payload={"policy_json": "{not-valid-json"},
        )


# ---------------------------------------------------------------------------
# 2. End-to-End Execution Across All 6 Domain Handlers
# ---------------------------------------------------------------------------


def test_all_domain_handlers_execute_via_worker_without_duplicating_logic(
    test_db_session,
    tmp_path: Path,
    monkeypatch,
):
    repo_dir = _create_sample_project_dir(tmp_path)
    monkeypatch.setattr(settings, "LOCAL_REPOSITORY_ROOTS", [str(tmp_path.resolve())])

    SessionFactory = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_db_session.get_bind(),
    )
    svc = JobService(test_db_session, registry=default_job_registry)
    worker = JobWorker(
        session_factory=SessionFactory,
        registry=default_job_registry,
        worker_id="domain-worker-1",
    )

    # 1. repository.ingest (new local repository)
    ingest_job = svc.create_job(
        job_type="repository.ingest",
        payload={"source_type": "local", "local_path": str(repo_dir), "name": "sample-project"},
    )
    ingest_result = worker.run_once()
    assert ingest_result is not None
    assert ingest_result.status == JobStatus.SUCCEEDED.value
    assert ingest_result.progress_percent == 100.0
    assert ingest_result.result_json is not None
    repo_id = ingest_result.result_json["repository_id"]
    snapshot_id = ingest_result.result_json["snapshot_id"]
    assert ingest_result.repository_id == repo_id
    assert ingest_result.result_json["file_count"] >= 4

    # 2. analysis.static
    analysis_job = svc.create_job(
        job_type="analysis.static",
        repository_id=repo_id,
        payload={"snapshot_id": snapshot_id},
    )
    analysis_result = worker.run_once()
    assert analysis_result.id == analysis_job.id
    assert analysis_result.status == JobStatus.SUCCEEDED.value
    assert analysis_result.result_json["files_analyzed"] >= 2
    assert analysis_result.result_json["findings_count"] >= 1

    # 3. dependency.scan
    dep_job = svc.create_job(
        job_type="dependency.scan",
        repository_id=repo_id,
        payload={"snapshot_id": snapshot_id},
    )
    dep_result = worker.run_once()
    assert dep_result.id == dep_job.id
    assert dep_result.status == JobStatus.SUCCEEDED.value
    assert dep_result.result_json["manifest_files_count"] >= 1
    assert dep_result.result_json["dependencies_discovered"] >= 1

    # 4. architecture.analyze
    arch_job = svc.create_job(
        job_type="architecture.analyze",
        repository_id=repo_id,
        payload={"snapshot_id": snapshot_id},
    )
    arch_result = worker.run_once()
    assert arch_result.id == arch_job.id
    assert arch_result.status == JobStatus.SUCCEEDED.value
    assert arch_result.result_json["modules_analyzed"] >= 2
    assert arch_result.result_json["internal_edges_count"] >= 1

    # 5. search.index
    search_job = svc.create_job(
        job_type="search.index",
        repository_id=repo_id,
        payload={"snapshot_id": snapshot_id},
    )
    search_result = worker.run_once()
    assert search_result.id == search_job.id
    assert search_result.status == JobStatus.SUCCEEDED.value
    assert search_result.result_json["chunk_count"] >= 1
    assert search_result.result_json["files_indexed"] >= 1

    # 6. health.assess
    health_job = svc.create_job(
        job_type="health.assess",
        repository_id=repo_id,
        payload={"snapshot_id": snapshot_id},
    )
    health_result = worker.run_once()
    assert health_result.id == health_job.id
    assert health_result.status == JobStatus.SUCCEEDED.value
    assert health_result.result_json["overall_score"] is not None
    assert health_result.result_json["snapshot_id"] == snapshot_id


def test_domain_handler_failure_propagation_including_search_index(
    test_db_session,
    tmp_path: Path,
    monkeypatch,
):
    repo_dir = _create_sample_project_dir(tmp_path)
    monkeypatch.setattr(settings, "LOCAL_REPOSITORY_ROOTS", [str(tmp_path.resolve())])

    SessionFactory = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_db_session.get_bind(),
    )
    svc = JobService(test_db_session, registry=default_job_registry)
    worker = JobWorker(
        session_factory=SessionFactory,
        registry=default_job_registry,
        worker_id="domain-fail-worker",
    )

    ingest_job = svc.create_job(
        job_type="repository.ingest",
        payload={"source_type": "local", "local_path": str(repo_dir)},
    )
    ingested = worker.run_once()
    repo_id = ingested.result_json["repository_id"]
    snapshot_id = ingested.result_json["snapshot_id"]

    # Force CodeIndexingService failure by mocking execute_index_run returning failed run
    from backend.app.services.search import indexing_service as idx_mod

    async def fake_failed_index(*_args, **_kwargs):
        from backend.app.models.base import CodeIndexRun

        run = CodeIndexRun(
            id="failed-idx-1",
            repository_id=repo_id,
            snapshot_id=snapshot_id,
            status="failed",
            chunk_count=0,
            files_indexed=0,
            files_skipped=0,
            embedding_provider="none",
            embedding_model="none",
            failure_code="INDEXING_ERROR",
            failure_reason="Simulated chunker error with token=ghp_SecretToken999999",
            summary_json={},
        )
        return run

    monkeypatch.setattr(idx_mod.CodeIndexingService, "execute_index_run", fake_failed_index)

    search_job = svc.create_job(
        job_type="search.index",
        repository_id=repo_id,
        payload={"snapshot_id": snapshot_id},
        max_retries=0,
    )
    failed_job = worker.run_once()
    assert failed_job.id == search_job.id
    assert failed_job.status == JobStatus.FAILED.value
    assert "Simulated chunker error" in (failed_job.error_summary or "")
    assert "ghp_SecretToken999999" not in (failed_job.error_summary or "")


# ---------------------------------------------------------------------------
# 3. Heartbeat Behavior During Long-Running Execution
# ---------------------------------------------------------------------------


def test_worker_heartbeat_updates_during_long_running_job_without_overwriting_state(tmp_path: Path):
    db_file = tmp_path / "heartbeat_test.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    from backend.app.models.base import Base

    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    reg = JobHandlerRegistry()
    reg.register(SlowHeartbeatTestHandler())

    with SessionFactory() as db:
        svc = JobService(db, registry=reg)
        job = svc.create_job(job_type="test.slow_heartbeat")
        job_id = job.id

    worker = JobWorker(
        session_factory=SessionFactory,
        registry=reg,
        worker_id="hb-worker-1",
        heartbeat_interval_seconds=0.05,
    )
    finished = worker.run_once()

    assert finished is not None
    assert finished.status == JobStatus.SUCCEEDED.value
    assert finished.progress_percent == 100.0
    assert finished.result_json == {"elapsed_verified": True}
    assert finished.heartbeat_at is not None
    assert worker.heartbeats_sent >= 2

    engine.dispose()


# ---------------------------------------------------------------------------
# 4. Worker Entrypoint Startup, Shutdown & Config Tests
# ---------------------------------------------------------------------------


def test_worker_entrypoint_cli_parser_and_graceful_shutdown(tmp_path: Path):
    db_file = tmp_path / "entrypoint_test.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    from backend.app.models.base import Base

    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    parser = build_arg_parser()
    args = parser.parse_args(
        [
            "--worker-id",
            "cli-w-1",
            "--poll-interval",
            "0.2",
            "--heartbeat-interval",
            "0.1",
            "--stale-after",
            "60",
            "--job-types",
            "system.noop,health.assess",
            "--run-once",
        ]
    )
    assert args.worker_id == "cli-w-1"
    assert args.poll_interval == 0.2
    assert args.heartbeat_interval == 0.1
    assert args.stale_after == 60
    assert args.run_once is True

    with SessionFactory() as db:
        svc = JobService(db, registry=default_job_registry)
        j = svc.create_job(job_type="system.noop", payload={"steps": 1, "message": "cli-ok"})
        job_id = j.id

    stop_event = threading.Event()
    t = threading.Thread(
        target=lambda: (time.sleep(0.2), stop_event.set()),
        daemon=True,
    )
    t.start()

    executed = run_worker(
        worker_id="entry-worker-1",
        poll_interval_seconds=0.05,
        heartbeat_interval_seconds=0.05,
        stale_after_seconds=60,
        stop_event=stop_event,
        session_factory=SessionFactory,
        registry=default_job_registry,
        dispose_on_exit=False,
    )
    assert executed == 1

    with SessionFactory() as db:
        completed = JobService(db).get_job(job_id)
        assert completed.status == JobStatus.SUCCEEDED.value
        assert completed.worker_id == "entry-worker-1"

    engine.dispose()


# ---------------------------------------------------------------------------
# 5. Docker Compose Worker Service Validation
# ---------------------------------------------------------------------------


def test_docker_compose_defines_independent_worker_service():
    compose_path = Path(__file__).resolve().parent.parent.parent / "docker-compose.yml"
    data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    services = data.get("services", {})
    assert {"db", "backend", "worker", "frontend"}.issubset(services.keys())

    worker_svc = services["worker"]
    assert worker_svc["build"]["context"] == "./backend"
    assert worker_svc["command"] == ["python", "-m", "backend.app.workers"]
    assert worker_svc["depends_on"]["db"]["condition"] == "service_healthy"
    assert "backend" not in worker_svc.get("depends_on", {})
    assert "ports" not in worker_svc
    assert "healthcheck" in worker_svc
    assert worker_svc.get("stop_grace_period") is not None


# ---------------------------------------------------------------------------
# 6. Async Domain APIs & Synchronous Backward Compatibility Tests
# ---------------------------------------------------------------------------


def test_async_domain_endpoints_queue_jobs_without_blocking_and_preserve_sync(
    test_client_with_db,
    test_db_session,
    tmp_path: Path,
    monkeypatch,
):
    repo_dir = _create_sample_project_dir(tmp_path)
    monkeypatch.setattr(settings, "LOCAL_REPOSITORY_ROOTS", [str(tmp_path.resolve())])

    # Discover registered job types
    types_resp = test_client_with_db.get("/api/v1/jobs/types")
    assert types_resp.status_code == 200
    type_names = {item["job_type"] for item in types_resp.json()}
    assert {
        "repository.ingest",
        "analysis.static",
        "dependency.scan",
        "architecture.analyze",
        "search.index",
        "health.assess",
    }.issubset(type_names)

    # 1. Existing synchronous ingest still works backward-compatibly
    sync_ingest = test_client_with_db.post(
        "/api/v1/repositories",
        json={"source_type": "local", "local_path": str(repo_dir)},
    )
    assert sync_ingest.status_code == 201
    repo_data = sync_ingest.json()
    repo_id = repo_data["id"]
    snap_id = repo_data["latest_snapshot"]["id"]

    # 2. Async submission routes validate params and return 202 with queued job metadata
    async_calls = [
        (
            "/api/v1/repositories/async",
            {"source_type": "local", "local_path": str(repo_dir), "name": "async-sample"},
            "repository.ingest",
        ),
        (
            f"/api/v1/repositories/{repo_id}/reingest/async",
            {"local_path": str(repo_dir)},
            "repository.ingest",
        ),
        (
            f"/api/v1/repositories/{repo_id}/analyses/async",
            {"snapshot_id": snap_id},
            "analysis.static",
        ),
        (
            f"/api/v1/repositories/{repo_id}/dependency-analyses/async",
            {"snapshot_id": snap_id},
            "dependency.scan",
        ),
        (
            f"/api/v1/repositories/{repo_id}/architecture/async",
            {"snapshot_id": snap_id},
            "architecture.analyze",
        ),
        (
            f"/api/v1/repositories/{repo_id}/snapshots/{snap_id}/index/async",
            {"force_reindex": False},
            "search.index",
        ),
        (
            f"/api/v1/repositories/{repo_id}/health/async?snapshot_id={snap_id}",
            None,
            "health.assess",
        ),
    ]

    submitted_ids = []
    for idx, (url, body, expected_type) in enumerate(async_calls):
        resp = test_client_with_db.post(
            url,
            json=body,
            headers={"Idempotency-Key": f"async-call-{idx}"},
        )
        assert resp.status_code == 202, f"Unexpected status on {url}: {resp.text}"
        payload = resp.json()
        assert payload["job_type"] == expected_type
        assert payload["status"] == "queued"
        assert payload["status_url"] == f"/api/v1/jobs/{payload['job_id']}/status"
        assert payload["job_url"] == f"/api/v1/jobs/{payload['job_id']}"
        submitted_ids.append(payload["job_id"])

        # Duplicate Idempotency-Key returns 409 CONFLICT
        dup = test_client_with_db.post(
            url,
            json=body,
            headers={"Idempotency-Key": f"async-call-{idx}"},
        )
        assert dup.status_code == 409

    # Missing repo / bad snapshot rejected at API boundary
    assert test_client_with_db.post("/api/v1/repositories/missing/analyses/async").status_code == 404
    assert (
        test_client_with_db.post(
            f"/api/v1/repositories/{repo_id}/analyses/async",
            json={"snapshot_id": "nonexistent-snap"},
        ).status_code
        == 404
    )

    # Jobs remain queued in DB until worker processes them (HTTP did NOT execute heavy analysis)
    for jid in submitted_ids:
        status_poll = test_client_with_db.get(f"/api/v1/jobs/{jid}/status")
        assert status_poll.status_code == 200
        assert status_poll.json()["status"] == "queued"
