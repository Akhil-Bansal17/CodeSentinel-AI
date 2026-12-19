"""Unit and integration tests for CodeSentinel AI 2.0 Phase 4 Repository Intelligence."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend.app.core.database import get_db
from backend.app.core.exceptions import ConflictError, EntityValidationError
from backend.app.handlers.base import JobContext, JobHandler
from backend.app.handlers.registry import JobHandlerRegistry, default_job_registry
from backend.app.main import app
from backend.app.models import (
    AnalysisFinding,
    AnalysisRun,
    ArchitectureRun,
    ArchitectureViolation,
    Base,
    CodebaseHealthAssessment,
    DependencyRun,
    DependencyVulnerability,
    IntelligenceRunStatus,
    IntelligenceStepStatus,
    Job,
    JobStatus,
    Repository,
    RepositoryDependency,
    RepositoryIntelligenceRun,
    RepositorySnapshot,
)
from backend.app.services.intelligence.aggregator import IntelligenceAggregatorService
from backend.app.services.intelligence.orchestrator import (
    IntelligenceOrchestratorService,
    calculate_intelligence_progress,
)
from backend.app.services.job_service import JobService
from backend.app.workers.job_worker import JobWorker


# ---------------------------------------------------------------------------
# Deterministic Stub Handlers (testing orchestration DAG without domain fakes in prod)
# ---------------------------------------------------------------------------


class _IngestStub(JobHandler):
    job_type = "repository.ingest"
    is_idempotent = True
    requires_repository = False

    def __init__(self, should_fail: bool = False):
        self.should_fail = should_fail
        self.calls = 0

    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        self.calls += 1
        if self.should_fail:
            raise RuntimeError("GitHub download failed")
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=context.repository_id,
            status="completed",
            branch="main",
            commit_sha="deadbeef",
            started_at=datetime.now(timezone.utc),
            completed_at=datetime.now(timezone.utc),
            file_count=4,
            source_file_count=3,
            total_lines_of_code=120,
        )
        context.db.add(snap)
        context.db.commit()
        return {"repository_id": context.repository_id, "snapshot_id": snap.id, "status": "completed"}


class _DomainStepStub(JobHandler):
    def __init__(self, job_type: str, result_key: str, *, fail_once: bool = False, fail_always: bool = False):
        self.job_type = job_type
        self.is_idempotent = True
        self.requires_repository = True
        self._result_key = result_key
        self._fail_once = fail_once
        self._fail_always = fail_always
        self.calls = 0

    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        self.calls += 1
        context.update_progress(50.0, stage="working")
        context.check_cancelled()
        if self._fail_always or (self._fail_once and self.calls == 1):
            raise RuntimeError(f"Simulated error in {self.job_type}")
        return {
            self._result_key: f"res-{self.job_type}-{self.calls}",
            "snapshot_id": context.payload.get("snapshot_id"),
            "repository_id": context.repository_id,
        }


def _make_session_factory(tmp_path: Path, name: str = "intel_test.db"):
    db_file = tmp_path / name
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    Base.metadata.create_all(bind=engine)
    return engine, sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _seed_repo_with_snapshot(db, *, with_snapshot: bool = True):
    repo = Repository(
        id=str(uuid.uuid4()),
        name="intel-repo",
        source_type="local",
        source_identifier="/workspace/intel-repo",
        status="completed" if with_snapshot else "registered",
    )
    db.add(repo)
    snap = None
    if with_snapshot:
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            status="completed",
            branch="main",
            commit_sha="1234567",
            started_at=datetime.now(timezone.utc),
            completed_at=datetime.now(timezone.utc),
            file_count=5,
            source_file_count=4,
            total_lines_of_code=200,
        )
        db.add(snap)
    db.commit()
    return repo, snap


def _build_stub_registry(*, arch_fail_once: bool = False, ingest_fail: bool = False):
    reg = JobHandlerRegistry()
    ingest = _IngestStub(should_fail=ingest_fail)
    static_h = _DomainStepStub("analysis.static", "analysis_run_id")
    dep_h = _DomainStepStub("dependency.scan", "dependency_run_id")
    arch_h = _DomainStepStub("architecture.analyze", "architecture_run_id", fail_once=arch_fail_once)
    search_h = _DomainStepStub("search.index", "index_run_id")
    health_h = _DomainStepStub("health.assess", "assessment_id")
    cicd_h = _DomainStepStub("cicd.audit", "audit_id")
    for h in (ingest, static_h, dep_h, arch_h, search_h, health_h, cicd_h):
        reg.register(h)
    return reg, {
        "repository.ingest": ingest,
        "analysis.static": static_h,
        "dependency.scan": dep_h,
        "architecture.analyze": arch_h,
        "search.index": search_h,
        "health.assess": health_h,
        "cicd.audit": cicd_h,
    }


def test_capability_validation_and_dag_execution_order(tmp_path: Path):
    engine, SessionFactory = _make_session_factory(tmp_path)
    reg, stubs = _build_stub_registry()

    with SessionFactory() as db:
        repo, snap = _seed_repo_with_snapshot(db, with_snapshot=True)
        orch = IntelligenceOrchestratorService(db, registry=reg)

        with pytest.raises(EntityValidationError):
            orch.create_intelligence_run(repo.id, capabilities=[])
        with pytest.raises(EntityValidationError):
            orch.create_intelligence_run(repo.id, capabilities=["unknown.engine"])
        with pytest.raises(EntityValidationError):
            orch.create_intelligence_run(repo.id, snapshot_id=snap.id, reingest=True)

        run = orch.create_intelligence_run(repo.id)
        assert run.status == IntelligenceRunStatus.QUEUED.value
        assert run.snapshot_id == snap.id
        # Stage B + search.index scheduled immediately (up to MAX_CONCURRENT=4); health.assess awaits Stage B barrier
        steps_by_cap = {s.capability: s for s in run.steps}
        assert steps_by_cap["health.assess"].status == IntelligenceStepStatus.PENDING_DEPENDENCY.value
        assert steps_by_cap["health.assess"].job_id is None
        assert run.progress_percent == 0.0
        run_id = run.id

    worker = JobWorker(session_factory=SessionFactory, registry=reg, worker_id="w-1", heartbeat_interval_seconds=0)
    worker.run_pending(max_jobs=10)

    with SessionFactory() as db:
        finished = IntelligenceOrchestratorService(db, registry=reg).get_run(run_id)
        assert finished.status == IntelligenceRunStatus.SUCCEEDED.value
        assert finished.progress_percent == 100.0
        assert finished.completed_at is not None
        assert finished.active_dedup_key is None
        for step in finished.steps:
            assert step.status == IntelligenceStepStatus.SUCCEEDED.value
            assert step.result_ref_json is not None

    assert stubs["health.assess"].calls == 1
    assert stubs["analysis.static"].calls == 1
    engine.dispose()


def test_duplicate_prevention_and_idempotency(tmp_path: Path):
    engine, SessionFactory = _make_session_factory(tmp_path)
    reg, _ = _build_stub_registry()

    with SessionFactory() as db:
        repo, _ = _seed_repo_with_snapshot(db, with_snapshot=True)
        orch = IntelligenceOrchestratorService(db, registry=reg)

        run1 = orch.create_intelligence_run(repo.id, idempotency_key="idem-intel-1")
        # Identical active run rejected even without matching idempotency_key
        with pytest.raises(ConflictError, match="already active"):
            orch.create_intelligence_run(repo.id)
        with pytest.raises(ConflictError, match="idempotency_key"):
            orch.create_intelligence_run(repo.id, idempotency_key="idem-intel-1")
        run1_id = run1.id

    worker = JobWorker(session_factory=SessionFactory, registry=reg, worker_id="w-1", heartbeat_interval_seconds=0)
    worker.run_pending(max_jobs=10)

    with SessionFactory() as db:
        orch = IntelligenceOrchestratorService(db, registry=reg)
        finished = orch.get_run(run1_id)
        assert finished.active_dedup_key is None
        # Once terminal, a fresh run can be started safely (with a distinct or no idempotency key)
        run2 = orch.create_intelligence_run(repo.id)
        assert run2.id != run1_id

    engine.dispose()


def test_partial_failure_selective_retry_and_snapshot_boundary(tmp_path: Path):
    engine, SessionFactory = _make_session_factory(tmp_path)
    reg, stubs = _build_stub_registry(arch_fail_once=True)

    with SessionFactory() as db:
        repo, snap = _seed_repo_with_snapshot(db, with_snapshot=True)
        run = IntelligenceOrchestratorService(db, registry=reg).create_intelligence_run(repo.id)
        run_id = run.id
        repo_id = repo.id
        snap_id = snap.id

    worker = JobWorker(session_factory=SessionFactory, registry=reg, worker_id="w-1", heartbeat_interval_seconds=0)
    worker.run_pending(max_jobs=15)

    with SessionFactory() as db:
        orch = IntelligenceOrchestratorService(db, registry=reg)
        partial = orch.get_run(run_id)
        assert partial.status == IntelligenceRunStatus.PARTIALLY_SUCCEEDED.value
        # 4 of 5 steps succeeded -> 80% completion, NOT falsely 100%
        assert partial.progress_percent == 80.0
        steps = {s.capability: s for s in partial.steps}
        assert steps["architecture.analyze"].status == IntelligenceStepStatus.FAILED.value
        assert steps["health.assess"].status == IntelligenceStepStatus.SUCCEEDED.value

        # Retry failed step ONLY
        retried = orch.retry_failed_steps(run_id)
        assert retried.status == IntelligenceRunStatus.RUNNING.value
        # Progress does not drop backward during retry
        assert retried.progress_percent >= 80.0

    worker.run_pending(max_jobs=5)

    with SessionFactory() as db:
        completed = IntelligenceOrchestratorService(db, registry=reg).get_run(run_id)
        assert completed.status == IntelligenceRunStatus.SUCCEEDED.value
        assert completed.progress_percent == 100.0
        # Succeeded steps were NOT re-run; only architecture.analyze ran a 2nd time
        assert stubs["analysis.static"].calls == 1
        assert stubs["dependency.scan"].calls == 1
        assert stubs["search.index"].calls == 1
        assert stubs["health.assess"].calls == 1
        assert stubs["architecture.analyze"].calls == 2

    # Verify snapshot-change safety check prevents retrying stale partial runs
    with SessionFactory() as db:
        reg2, _ = _build_stub_registry(arch_fail_once=True)
        run_stale = IntelligenceOrchestratorService(db, registry=reg2).create_intelligence_run(repo_id)
        stale_id = run_stale.id
    worker2 = JobWorker(session_factory=SessionFactory, registry=reg2, worker_id="w-2", heartbeat_interval_seconds=0)
    worker2.run_pending(max_jobs=10)

    with SessionFactory() as db:
        # Simulate a newer completed snapshot ingested since stale run started
        newer_snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo_id,
            status="completed",
            branch="main",
            commit_sha="feedbeef",
            started_at=datetime.now(timezone.utc),
            completed_at=datetime.now(timezone.utc),
        )
        assert newer_snap.id != snap_id
        db.add(newer_snap)
        db.commit()

        with pytest.raises(ConflictError, match="snapshot has changed"):
            IntelligenceOrchestratorService(db, registry=reg2).retry_failed_steps(stale_id)

    engine.dispose()


def test_stage_a_failure_blocks_downstream_steps_and_marks_run_failed(tmp_path: Path):
    engine, SessionFactory = _make_session_factory(tmp_path)
    reg, stubs = _build_stub_registry(ingest_fail=True)

    with SessionFactory() as db:
        repo, _ = _seed_repo_with_snapshot(db, with_snapshot=False)
        run = IntelligenceOrchestratorService(db, registry=reg).create_intelligence_run(
            repo.id,
            capabilities=["repository.ingest", "analysis.static", "health.assess"],
        )
        run_id = run.id

    worker = JobWorker(session_factory=SessionFactory, registry=reg, worker_id="w-1", heartbeat_interval_seconds=0)
    worker.run_pending(max_jobs=5)

    with SessionFactory() as db:
        failed = IntelligenceOrchestratorService(db, registry=reg).get_run(run_id)
        assert failed.status == IntelligenceRunStatus.FAILED.value
        assert failed.progress_percent < 100.0
        steps = {s.capability: s for s in failed.steps}
        assert steps["repository.ingest"].status == IntelligenceStepStatus.FAILED.value
        assert steps["analysis.static"].status == IntelligenceStepStatus.BLOCKED.value
        assert steps["health.assess"].status == IntelligenceStepStatus.BLOCKED.value
        assert stubs["analysis.static"].calls == 0

    engine.dispose()


def test_cooperative_cancellation_waits_for_running_child_before_cancelled(tmp_path: Path):
    engine, SessionFactory = _make_session_factory(tmp_path)
    reg, _ = _build_stub_registry()

    with SessionFactory() as db:
        repo, _ = _seed_repo_with_snapshot(db, with_snapshot=True)
        run = IntelligenceOrchestratorService(db, registry=reg).create_intelligence_run(repo.id)
        run_id = run.id

        # Simulate one Stage B child already claimed and RUNNING
        static_step = next(s for s in run.steps if s.capability == "analysis.static")
        job_svc = JobService(db, registry=reg)
        job_svc.claim_job(static_step.job_id, "worker-running")

        cancelling = IntelligenceOrchestratorService(db, registry=reg).cancel_run(
            run_id, reason="User halted assessment"
        )
        # Cannot transition to CANCELLED while running child hasn't reached checkpoint
        assert cancelling.status == IntelligenceRunStatus.CANCELLING.value
        assert cancelling.cancel_requested is True
        assert cancelling.completed_at is None

        # Running child reaches cooperative cancellation checkpoint and finalizes
        job_svc.finalize_cancellation(static_step.job_id, reason="Checkpoint reached")
        settled = IntelligenceOrchestratorService(db, registry=reg).on_child_job_update(static_step.job_id)
        assert settled is not None
        assert settled.status == IntelligenceRunStatus.CANCELLED.value
        assert settled.completed_at is not None
        assert settled.progress_percent < 100.0

    engine.dispose()


def test_restart_recovery_advances_stranded_intelligence_run(tmp_path: Path):
    engine, SessionFactory = _make_session_factory(tmp_path)
    reg, stubs = _build_stub_registry()

    with SessionFactory() as db:
        repo, _ = _seed_repo_with_snapshot(db, with_snapshot=True)
        run = IntelligenceOrchestratorService(db, registry=reg).create_intelligence_run(
            repo.id,
            capabilities=["analysis.static", "health.assess"],
        )
        run_id = run.id
        static_step = next(s for s in run.steps if s.capability == "analysis.static")
        # Simulate crash: child job committed SUCCEEDED directly in DB before orchestrator hook ran
        svc = JobService(db, registry=reg)
        svc.claim_job(static_step.job_id, "crashed-worker")
        svc.mark_succeeded(static_step.job_id, result_json={"analysis_run_id": "run-x"})

    # Fresh worker starts with recover_on_start=True -> reconciles stranded run and drains Stage C
    worker = JobWorker(session_factory=SessionFactory, registry=reg, worker_id="recovery-worker", heartbeat_interval_seconds=0)
    worker.recover_interrupted_jobs()
    worker.run_pending(max_jobs=5)

    with SessionFactory() as db:
        recovered = IntelligenceOrchestratorService(db, registry=reg).get_run(run_id)
        assert recovered.status == IntelligenceRunStatus.SUCCEEDED.value
        assert stubs["health.assess"].calls == 1

    engine.dispose()


def test_cross_engine_grounded_evidence_aggregation_and_api_routes(tmp_path: Path):
    engine, SessionFactory = _make_session_factory(tmp_path, "intel_api.db")

    with SessionFactory() as db:
        repo, snap = _seed_repo_with_snapshot(db, with_snapshot=True)

        a_run = AnalysisRun(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            status="completed",
            files_discovered=3,
            files_analyzed=3,
            findings_count=2,
            summary_json={"severity_distribution": {"HIGH": 1, "MEDIUM": 1}},
        )
        db.add(a_run)
        db.flush()
        db.add_all(
            [
                AnalysisFinding(
                    id=str(uuid.uuid4()),
                    analysis_run_id=a_run.id,
                    repository_id=repo.id,
                    snapshot_id=snap.id,
                    rule_id="PYSEC_EVAL",
                    rule_name="Eval Call",
                    title="Unsafe eval",
                    description="Avoid eval",
                    severity="HIGH",
                    category="SECURITY",
                    file_path="src/auth.py",
                    start_line=12,
                    evidence_summary="eval(x)",
                    fingerprint="fp-1",
                ),
                AnalysisFinding(
                    id=str(uuid.uuid4()),
                    analysis_run_id=a_run.id,
                    repository_id=repo.id,
                    snapshot_id=snap.id,
                    rule_id="PY_COMPLEXITY",
                    rule_name="Complexity",
                    title="High complexity",
                    description="Refactor function",
                    severity="MEDIUM",
                    category="COMPLEXITY",
                    file_path="src/auth.py",
                    start_line=25,
                    evidence_summary="cc=15",
                    fingerprint="fp-2",
                ),
            ]
        )

        dep_run = DependencyRun(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            status="completed",
            manifest_files_count=1,
            dependencies_discovered=1,
            dependencies_resolved=1,
            vulnerabilities_count=1,
            summary_json={"vulnerabilities_by_severity": {"HIGH": 1}},
        )
        db.add(dep_run)
        db.flush()
        dep_pkg = RepositoryDependency(
            id=str(uuid.uuid4()),
            dependency_run_id=dep_run.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            manifest_path="requirements.txt",
            ecosystem="pypi",
            package_name="requests",
            original_package_name="requests",
            resolved_version="2.20.0",
            parser_name="requirements",
        )
        db.add(dep_pkg)
        db.flush()
        db.add(
            DependencyVulnerability(
                id=str(uuid.uuid4()),
                dependency_run_id=dep_run.id,
                dependency_id=dep_pkg.id,
                repository_id=repo.id,
                snapshot_id=snap.id,
                advisory_id="GHSA-req-1",
                ecosystem="pypi",
                package_name="requests",
                resolved_version="2.20.0",
                affected_range="<2.31.0",
                severity="HIGH",
                remediation_version="2.31.0",
                manifest_path="requirements.txt",
                evidence_summary="Vulnerable requests",
                fingerprint="dep-fp-1",
            )
        )

        arch_run = ArchitectureRun(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            status="completed",
            modules_analyzed=2,
            internal_edges_count=1,
            external_deps_count=1,
            cycles_count=1,
            violations_count=1,
            summary_json={
                "graph": {
                    "modules": {
                        "src/auth.py": {
                            "path": "src/auth.py",
                            "afferent_coupling": 2,
                            "efferent_coupling": 3,
                            "instability": 0.6,
                        }
                    },
                    "external_edges": [
                        {
                            "source_path": "src/auth.py",
                            "target_path": "requests",
                            "specifier": "requests",
                            "line_number": 3,
                        }
                    ],
                    "cycles": [{"id": "scc-1", "modules": ["src/auth.py", "src/db.py"], "length": 2}],
                }
            },
        )
        db.add(arch_run)
        db.flush()
        db.add(
            ArchitectureViolation(
                id=str(uuid.uuid4()),
                architecture_run_id=arch_run.id,
                repository_id=repo.id,
                snapshot_id=snap.id,
                rule_id="LAYER_01",
                policy_id="pol-1",
                source_module="src/auth.py",
                target_module="src/db.py",
                edge_specifier="src.db",
                line_number=4,
                violated_boundary="auth -> db",
                description="Forbidden direct DB import",
                remediation="Use service",
                fingerprint="arch-fp-1",
            )
        )

        health = CodebaseHealthAssessment(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            analysis_run_id=a_run.id,
            dependency_run_id=dep_run.id,
            architecture_run_id=arch_run.id,
            overall_score=74.5,
            status="completed",
        )
        db.add(health)

        # Build completed run with step refs pointing at persisted records
        intel_run = RepositoryIntelligenceRun(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            status=IntelligenceRunStatus.SUCCEEDED.value,
            progress_percent=100.0,
            current_stage="succeeded",
            requested_capabilities_json=["analysis.static", "dependency.scan", "architecture.analyze", "health.assess"],
        )
        db.add(intel_run)
        db.flush()
        from backend.app.models import IntelligenceRunStep

        db.add_all(
            [
                IntelligenceRunStep(
                    intelligence_run_id=intel_run.id,
                    capability="analysis.static",
                    stage_group="core_intelligence",
                    execution_order=2,
                    status="succeeded",
                    result_ref_json={"analysis_run_id": a_run.id},
                ),
                IntelligenceRunStep(
                    intelligence_run_id=intel_run.id,
                    capability="dependency.scan",
                    stage_group="core_intelligence",
                    execution_order=3,
                    status="succeeded",
                    result_ref_json={"dependency_run_id": dep_run.id},
                ),
                IntelligenceRunStep(
                    intelligence_run_id=intel_run.id,
                    capability="architecture.analyze",
                    stage_group="core_intelligence",
                    execution_order=4,
                    status="succeeded",
                    result_ref_json={"architecture_run_id": arch_run.id},
                ),
                IntelligenceRunStep(
                    intelligence_run_id=intel_run.id,
                    capability="health.assess",
                    stage_group="final_intelligence",
                    execution_order=6,
                    status="succeeded",
                    result_ref_json={"assessment_id": health.id},
                ),
            ]
        )
        db.commit()

        agg = IntelligenceAggregatorService(db).aggregate_run(intel_run)
        assert agg["totals"]["static_findings"] == 2
        assert agg["totals"]["dependency_vulnerabilities"] == 1
        assert agg["totals"]["architecture_violations"] == 1
        assert agg["totals"]["health_score"] == 74.5
        mod_links = agg["evidence_links"]["module_finding_links"]
        assert len(mod_links) == 1
        assert mod_links[0]["file_path"] == "src/auth.py"
        assert mod_links[0]["static_finding_count"] == 2
        assert mod_links[0]["architecture_violation_count"] == 1
        assert mod_links[0]["cycle_ids"] == ["scc-1"]

        dep_links = agg["evidence_links"]["dependency_module_links"]
        assert len(dep_links) == 1
        assert dep_links[0]["package_name"] == "requests"
        assert dep_links[0]["importing_modules"] == ["src/auth.py"]
        assert agg["evidence_links"]["health_provenance"]["analysis_run_id"] == a_run.id

        seeded_run_id = intel_run.id
        repo_id = repo.id

    # Exercise API routes cleanly against real FastAPI router
    def _override_db():
        with SessionFactory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)

        list_resp = client.get(f"/api/v1/repositories/{repo_id}/intelligence-runs")
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 1

        detail_resp = client.get(f"/api/v1/intelligence-runs/{seeded_run_id}")
        assert detail_resp.status_code == 200
        body = detail_resp.json()
        assert body["aggregated"]["evidence_links"]["module_finding_links"][0]["file_path"] == "src/auth.py"

        create_resp = client.post(
            f"/api/v1/repositories/{repo_id}/intelligence-runs",
            json={"capabilities": ["analysis.static", "health.assess"]},
        )
        assert create_resp.status_code == 202
        created_id = create_resp.json()["id"]
        assert create_resp.json()["status"] == "queued"

        # Duplicate active request returns 409 Conflict
        dup_resp = client.post(
            f"/api/v1/repositories/{repo_id}/intelligence-runs",
            json={"capabilities": ["analysis.static", "health.assess"]},
        )
        assert dup_resp.status_code == 409

        cancel_resp = client.post(
            f"/api/v1/intelligence-runs/{created_id}/cancel",
            json={"reason": "API cancel check"},
        )
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "cancelled"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
