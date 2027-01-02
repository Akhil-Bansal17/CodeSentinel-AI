"""Database Reliability, Data Integrity & Query Optimization Tests (Engineering Sprint 03)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import get_db
from backend.app.core.exceptions import ConflictError
from backend.app.handlers.base import JobContext, JobHandler
from backend.app.handlers.registry import JobHandlerRegistry
from backend.app.models import (
    AnalysisFinding,
    AnalysisRun,
    ArchitectureRun,
    ArchitectureViolation,
    Base,
    CodeChunk,
    CodeIndexRun,
    CorrelationGroup,
    DependencyRun,
    DependencyVulnerability,
    EngineeringDecision,
    ImpactAnalysis,
    IntelligenceEntity,
    IntelligenceEvidence,
    IntelligenceRunStatus,
    IntelligenceStepStatus,
    Job,
    JobStatus,
    RemediationPlan,
    RemediationPlanLifecycleEvent,
    RemediationPlanRevision,
    RemediationPlanTask,
    RemediationStrategy,
    Repository,
    RepositoryDependency,
    RepositoryFile,
    RepositoryIntelligenceRun,
    RepositorySnapshot,
    RiskAssessment,
    RootCauseCandidate,
)
from backend.app.services.intelligence import (
    CorrelationEngine,
    EngineeringDecisionService,
    ImpactAnalysisService,
    IntelligenceExecutionMode,
    IntelligenceNormalizationPipeline,
    IntelligenceOrchestratorService,
    PlanActorContext,
    PlanScope,
    PlanStatus,
    RemediationPlanService,
    RemediationStrategyService,
    RiskAssessmentService,
    RootCauseAnalyzer,
    StrategyActorContext,
    StrategyEligibilityTier,
)
from backend.app.services.job_service import JobService
from backend.app.services.repository_service import RepositoryService


def _make_sqlite_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    return engine


@pytest.fixture
def db_session():
    engine = _make_sqlite_engine()
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = SessionLocal()
    try:
        yield session, engine
    finally:
        session.close()
        engine.dispose()


def _seed_full_pipeline_snapshot(db):
    now = datetime.now(timezone.utc)
    repo = Repository(
        id=str(uuid.uuid4()),
        name=f"sprint03-{uuid.uuid4().hex[:6]}",
        source_type="local",
        source_identifier=f"/workspace/sprint03-{uuid.uuid4().hex[:6]}",
        status="completed",
        created_at=now,
        updated_at=now,
    )
    snap = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        status="completed",
        branch="main",
        commit_sha="abc1234",
        started_at=now,
        completed_at=now,
        file_count=2,
        source_file_count=2,
        total_lines_of_code=150,
    )
    rf1 = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="src/auth.py",
        file_name="auth.py",
        extension=".py",
        language="Python",
        category="source",
        size_bytes=512,
        is_source_file=True,
        is_binary=False,
        line_count=80,
    )
    rf2 = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="src/api.py",
        file_name="api.py",
        extension=".py",
        language="Python",
        category="source",
        size_bytes=400,
        is_source_file=True,
        is_binary=False,
        line_count=70,
    )
    arun = AnalysisRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        findings_count=1,
    )
    finding = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="PYSEC001",
        rule_name="Dangerous eval",
        title="Eval usage in auth",
        description="Dynamic evaluation creates execution risk.",
        severity="CRITICAL",
        confidence="HIGH",
        category="SECURITY",
        file_path="src/auth.py",
        start_line=10,
        evidence_summary="eval(token)",
        fingerprint=f"fp-find-{uuid.uuid4().hex}",
    )
    drun = DependencyRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        dependencies_discovered=1,
        vulnerabilities_count=1,
    )
    dep = RepositoryDependency(
        id=str(uuid.uuid4()),
        dependency_run_id=drun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        manifest_path="requirements.txt",
        ecosystem="pypi",
        package_name="urllib3",
        original_package_name="urllib3",
        resolved_version="1.26.4",
        parser_name="requirements_parser",
    )
    vuln = DependencyVulnerability(
        id=str(uuid.uuid4()),
        dependency_run_id=drun.id,
        dependency_id=dep.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        advisory_id="GHSA-554",
        ecosystem="pypi",
        package_name="urllib3",
        resolved_version="1.26.4",
        remediation_version="1.26.18",
        affected_range="<1.26.18",
        severity="CRITICAL",
        manifest_path="requirements.txt",
        evidence_summary="Header leak",
        fingerprint=f"fp-vuln-{uuid.uuid4().hex}",
    )
    arch = ArchitectureRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        modules_analyzed=2,
        cycles_count=1,
        violations_count=1,
        summary_json={
            "graph": {
                "modules": {"src/auth.py": {"path": "src/auth.py"}, "src/api.py": {"path": "src/api.py"}},
                "internal_edges": [
                    {"source_path": "src/api.py", "target_path": "src/auth.py", "specifier": "src.auth", "line_number": 3}
                ],
                "external_edges": [
                    {"source_path": "src/auth.py", "target_path": "urllib3", "specifier": "urllib3", "line_number": 1}
                ],
                "cycles": [{"id": "cyc-1", "modules": ["src/auth.py", "src/api.py"], "length": 2}],
            }
        },
    )
    av = ArchitectureViolation(
        id=str(uuid.uuid4()),
        architecture_run_id=arch.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="ARCH-CYCLE-01",
        policy_id="layers",
        source_module="src/auth.py",
        target_module="src/api.py",
        edge_specifier="src.api",
        line_number=8,
        violated_boundary="auth -> api",
        description="Cyclic dependency",
        remediation="Invert boundary",
        severity="HIGH",
        confidence="HIGH",
        fingerprint=f"fp-av-{uuid.uuid4().hex}",
    )
    idx = CodeIndexRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        chunk_count=1,
        files_indexed=1,
    )
    chunk = CodeChunk(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        index_run_id=idx.id,
        relative_path="src/auth.py",
        file_name="auth.py",
        language="Python",
        chunk_index=0,
        chunk_type="function",
        symbol_name="check_auth",
        symbol_type="function",
        start_line=5,
        end_line=25,
        content="def check_auth(): pass",
        content_hash="a" * 64,
        chunk_fingerprint="b" * 64,
    )
    db.add_all([repo, snap, rf1, rf2, arun, finding, drun, dep, vuln, arch, av, idx, chunk])
    db.commit()
    return repo, snap


def test_list_repositories_eliminates_n_plus_1_queries(db_session):
    """RepositoryService.list_repositories executes constant 3 SQL statements regardless of page size."""
    db, engine = db_session
    now = datetime.now(timezone.utc)
    expected_latest = {}
    for i in range(15):
        rid = str(uuid.uuid4())
        db.add(
            Repository(
                id=rid,
                name=f"repo-{i:02d}",
                source_type="local",
                source_identifier=f"/repos/{i:02d}",
                status="completed",
                created_at=now + timedelta(seconds=i),
                updated_at=now,
            )
        )
        for s_idx in range(3):
            sid = str(uuid.uuid4())
            db.add(
                RepositorySnapshot(
                    id=sid,
                    repository_id=rid,
                    status="completed",
                    started_at=now + timedelta(minutes=s_idx),
                    created_at=now + timedelta(minutes=s_idx),
                    updated_at=now,
                )
            )
            if s_idx == 2:
                expected_latest[rid] = sid
    db.commit()

    sql_statements = []
    event.listen(
        engine,
        "before_cursor_execute",
        lambda _conn, _cur, stmt, _params, _ctx, _em: sql_statements.append(stmt),
    )

    resp = RepositoryService(db).list_repositories(page=1, page_size=10)
    assert resp.total == 15
    assert len(resp.items) == 10
    assert len(sql_statements) == 3
    for item in resp.items:
        assert item.latest_snapshot is not None
        assert item.latest_snapshot.id == expected_latest[item.id]


def test_delete_repository_with_restrict_plan_raises_conflict_and_rolls_back(db_session):
    """Deleting a repository referenced by immutable RemediationPlans fails with ConflictError and preserves data."""
    db, _ = db_session
    repo, snap = _seed_full_pipeline_snapshot(db)

    IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
    CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True)
    RootCauseAnalyzer(db).analyze_snapshot(repo.id, snap.id, persist=True)
    ImpactAnalysisService(db).analyze_snapshot(repo.id, snap.id, persist=True)
    RiskAssessmentService(db).assess_snapshot(repo.id, snap.id, persist=True)
    EngineeringDecisionService(db).evaluate_snapshot(repo.id, snap.id, persist=True)
    RemediationStrategyService(db).evaluate_and_persist(repo.id, snap.id, persist=True)

    strat = db.scalar(
        select(RemediationStrategy).where(
            RemediationStrategy.repository_id == repo.id,
            RemediationStrategy.snapshot_id == snap.id,
            RemediationStrategy.eligibility_tier != StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
        )
    )
    assert strat is not None
    RemediationStrategyService(db).select_strategy(
        repo.id,
        snap.id,
        strat.id,
        actor=StrategyActorContext(actor_id="user:eng", actor_type="human"),
        rationale="Approve remediation path",
    )
    plan_res = RemediationPlanService(db).compose_and_persist(
        repo.id,
        snap.id,
        selected_strategy_ids=[strat.id],
    )

    with pytest.raises(ConflictError, match="immutable remediation plans"):
        RepositoryService(db).delete_repository(repo.id)

    # Session must remain usable after ConflictError rollback, and plan/repo intact
    assert db.get(Repository, repo.id) is not None
    assert db.get(RemediationPlan, plan_res.plan_id) is not None


def test_get_db_rolls_back_on_unhandled_exception(monkeypatch):
    """get_db() explicitly rolls back uncommitted work before closing when a route raises."""
    engine = _make_sqlite_engine()
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    rollback_calls = []

    class TrackingSession(TestingSessionLocal.class_):
        def rollback(self):
            rollback_calls.append(True)
            super().rollback()

    monkeypatch.setattr(
        "backend.app.core.database.SessionLocal",
        sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=TrackingSession),
    )

    gen = get_db()
    db = next(gen)
    db.add(
        Repository(
            id=str(uuid.uuid4()),
            name="uncommitted-repo",
            source_type="local",
            source_identifier="/uncommitted",
            status="registered",
        )
    )
    with pytest.raises(RuntimeError, match="boom"):
        gen.throw(RuntimeError("boom"))

    assert len(rollback_calls) == 1
    verify_db = TestingSessionLocal()
    assert verify_db.scalar(select(Repository).where(Repository.name == "uncommitted-repo")) is None
    verify_db.close()
    engine.dispose()


def test_intelligence_persist_rollback_on_commit_error_and_retry_idempotency(db_session, monkeypatch):
    """All Phases 5.1-5.5.1 persistence methods roll back cleanly on failure and succeed on retry."""
    db, _ = db_session
    repo, snap = _seed_full_pipeline_snapshot(db)

    stages = [
        lambda: IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True),
        lambda: CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True),
        lambda: RootCauseAnalyzer(db).analyze_snapshot(repo.id, snap.id, persist=True),
        lambda: ImpactAnalysisService(db).analyze_snapshot(repo.id, snap.id, persist=True),
        lambda: RiskAssessmentService(db).assess_snapshot(repo.id, snap.id, persist=True),
        lambda: EngineeringDecisionService(db).evaluate_snapshot(repo.id, snap.id, persist=True),
    ]

    orig_commit = db.commit
    for stage_fn in stages:
        state = {"fail_next": True}

        def failing_commit():
            if state["fail_next"]:
                state["fail_next"] = False
                raise RuntimeError("simulated DB commit interruption")
            return orig_commit()

        monkeypatch.setattr(db, "commit", failing_commit)
        with pytest.raises(RuntimeError, match="simulated DB commit interruption"):
            stage_fn()

        # Session must already be rolled back cleanly so retrying immediately succeeds without PendingRollbackError
        monkeypatch.setattr(db, "commit", orig_commit)
        stage_fn()

    assert db.scalar(select(IntelligenceEvidence).where(IntelligenceEvidence.snapshot_id == snap.id)) is not None
    assert db.scalar(select(EngineeringDecision).where(EngineeringDecision.snapshot_id == snap.id)) is not None


def test_list_and_summary_optimizations_match_expected_counts(db_session):
    """SQL COUNT/LIMIT pagination and scalar summary projections preserve exact filters and totals."""
    db, _ = db_session
    repo, snap = _seed_full_pipeline_snapshot(db)

    IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
    CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True)
    RootCauseAnalyzer(db).analyze_snapshot(repo.id, snap.id, persist=True)
    ImpactAnalysisService(db).analyze_snapshot(repo.id, snap.id, persist=True)
    RiskAssessmentService(db).assess_snapshot(repo.id, snap.id, persist=True)
    EngineeringDecisionService(db).evaluate_snapshot(repo.id, snap.id, persist=True)

    corrs, corr_total = CorrelationEngine(db).list_correlations(repo.id, snap.id, page=1, page_size=5)
    corr_summary = CorrelationEngine(db).get_correlation_summary(repo.id, snap.id)
    assert corr_total == corr_summary["active_groups"]
    assert len(corrs) <= 5

    cands, cand_total = RootCauseAnalyzer(db).list_candidates(repo.id, snap.id, page=1, page_size=5)
    cand_summary = RootCauseAnalyzer(db).get_candidate_summary(repo.id, snap.id)
    assert cand_total == cand_summary["active_candidates"]
    assert len(cands) <= 5

    imps, imp_total = ImpactAnalysisService(db).list_impacts(repo.id, snap.id, page=1, page_size=5)
    imp_summary = ImpactAnalysisService(db).get_impact_summary(repo.id, snap.id)
    assert imp_total == imp_summary["active_analyses"]
    assert len(imps) <= 5

    risks, risk_total = RiskAssessmentService(db).list_risks(repo.id, snap.id, page=1, page_size=5)
    risk_summary = RiskAssessmentService(db).get_risk_summary(repo.id, snap.id)
    assert risk_total == risk_summary["active_assessments"]
    assert len(risks) <= 5

    decs, dec_total = EngineeringDecisionService(db).list_decisions(repo.id, snap.id, page=1, page_size=5)
    assert dec_total >= 1
    assert len(decs) == min(5, dec_total)

    # Empty filter fast-path check
    empty_decs, empty_total = EngineeringDecisionService(db).list_decisions(
        repo.id, snap.id, decision_outcome="nonexistent_outcome"
    )
    assert empty_decs == []
    assert empty_total == 0


def test_atomic_orchestrator_job_scheduling_and_create_job_savepoint(db_session):
    """JobService.create_job(commit=False) isolates savepoints and orchestrator schedules Stage B atomically."""
    db, _ = db_session
    repo, snap = _seed_full_pipeline_snapshot(db)

    class _NoOpHandler(JobHandler):
        def __init__(self, jt: str) -> None:
            self.job_type = jt

        def validate_payload(self, payload):
            return dict(payload)

        def execute(self, ctx: JobContext):
            return {"ok": True}

    reg = JobHandlerRegistry()
    for cap in (
        "repository.ingest",
        "analysis.static",
        "dependency.scan",
        "architecture.analyze",
        "search.index",
        "health.assess",
    ):
        reg.register(_NoOpHandler(cap))

    js = JobService(db, registry=reg)
    js.create_job(
        job_type="analysis.static",
        repository_id=repo.id,
        payload={"snapshot_id": snap.id},
        idempotency_key="dup-key-1",
    )

    # Uncommitted batch with savepoint rollback on ConflictError must not discard sibling uncommitted work
    j_ok = js.create_job(
        job_type="dependency.scan",
        repository_id=repo.id,
        payload={"snapshot_id": snap.id},
        idempotency_key="unique-batch-key",
        commit=False,
    )
    with pytest.raises(ConflictError):
        js.create_job(
            job_type="analysis.static",
            repository_id=repo.id,
            payload={"snapshot_id": snap.id},
            idempotency_key="dup-key-1",
            commit=False,
        )
    db.commit()
    assert db.get(Job, j_ok.id) is not None

    # Orchestrator atomic Stage B scheduling commits all parallel steps together
    orch = IntelligenceOrchestratorService(db, registry=reg)
    run = orch.create_intelligence_run(
        repo.id,
        snapshot_id=snap.id,
        capabilities=["analysis.static", "dependency.scan", "architecture.analyze"],
        execution_mode=IntelligenceExecutionMode.INTELLIGENCE_ONLY,
    )
    assert len(run.steps) == 3
    assert all(s.status == IntelligenceStepStatus.QUEUED.value and s.job_id is not None for s in run.steps)


def test_remediation_plan_historical_revision_and_concurrent_duplicate_prevention(tmp_path: Path):
    """Concurrent initial plan persistence yields one plan and one revision without duplicate rows."""
    db_file = tmp_path / "concurrent_plan.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    seed_db = SessionLocal()
    repo, snap = _seed_full_pipeline_snapshot(seed_db)
    IntelligenceNormalizationPipeline(seed_db).normalize_snapshot(repo.id, snap.id, persist=True)
    CorrelationEngine(seed_db).correlate_snapshot(repo.id, snap.id, persist=True)
    RootCauseAnalyzer(seed_db).analyze_snapshot(repo.id, snap.id, persist=True)
    ImpactAnalysisService(seed_db).analyze_snapshot(repo.id, snap.id, persist=True)
    RiskAssessmentService(seed_db).assess_snapshot(repo.id, snap.id, persist=True)
    EngineeringDecisionService(seed_db).evaluate_snapshot(repo.id, snap.id, persist=True)
    RemediationStrategyService(seed_db).evaluate_and_persist(repo.id, snap.id, persist=True)

    strat = seed_db.scalar(
        select(RemediationStrategy).where(
            RemediationStrategy.repository_id == repo.id,
            RemediationStrategy.snapshot_id == snap.id,
            RemediationStrategy.eligibility_tier != StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
        )
    )
    RemediationStrategyService(seed_db).select_strategy(
        repo.id,
        snap.id,
        strat.id,
        actor=StrategyActorContext(actor_id="user:lead", actor_type="human"),
        rationale="Primary fix",
    )
    strat_id = strat.id
    repo_id = repo.id
    snap_id = snap.id
    seed_db.close()

    barrier = threading.Barrier(4)

    def _worker():
        s = SessionLocal()
        try:
            barrier.wait(timeout=10)
            return RemediationPlanService(s).compose_and_persist(
                repo_id,
                snap_id,
                selected_strategy_ids=[strat_id],
                plan_scope=PlanScope.SINGLE_DECISION,
            )
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [f.result() for f in [pool.submit(_worker) for _ in range(4)]]

    assert len({r.plan_id for r in results}) == 1
    assert len({r.revision_id for r in results}) == 1
    assert sum(1 for r in results if not r.idempotent_hit) == 1
    assert sum(1 for r in results if r.idempotent_hit) == 3

    # Also verify historical revision preservation via create_revision
    check_db = SessionLocal()
    try:
        rev2 = RemediationPlanService(check_db).create_revision(
            repo_id,
            snap_id,
            results[0].plan_id,
            revision_reason="Add post-fix regression verification cycle",
            actor=PlanActorContext(actor_id="user:lead", actor_type="human"),
        )
        assert rev2.revision_number == 2
        revs = RemediationPlanService(check_db).list_revisions(repo_id, snap_id, results[0].plan_id)
        assert [r.revision_number for r in revs] == [1, 2]
        assert revs[0].status == PlanStatus.SUPERSEDED.value
        assert revs[0].is_current is False
        assert revs[1].is_current is True
        events = RemediationPlanService(check_db).list_lifecycle_events(
            repo_id, snap_id, results[0].plan_id
        )
        assert [e.sequence_no for e in events] == [1, 2, 3]
    finally:
        check_db.close()
        engine.dispose()


def test_alembic_upgrade_downgrade_upgrade_cycle_sqlite(tmp_path: Path):
    """Verify full Alembic chain upgrades cleanly to 0019 and safely downgrades/re-upgrades."""
    db_file = tmp_path / "mig_cycle.db"
    cfg = Config("backend/alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file}")

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0018_2_0_phase5_5_3")
    command.upgrade(cfg, "0019_2_0_phase5_5_3d")

    engine = create_engine(f"sqlite:///{db_file}")
    try:
        with engine.connect() as conn:
            ver = conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
            assert ver == "0019_2_0_phase5_5_3d"
    finally:
        engine.dispose()
