"""Comprehensive Integration, Failure-Isolation, Retry & Safety Tests for Phase 5.5.4."""

import builtins
from datetime import datetime, timezone
from pathlib import Path
import time
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import get_db
from backend.app.handlers.base import JobContext, JobHandler
from backend.app.handlers.registry import JobHandlerRegistry
from backend.app.main import app
from backend.app.models import (
    AnalysisFinding,
    AnalysisRun,
    ArchitectureRun,
    ArchitectureViolation,
    Base,
    CodeChunk,
    CodeIndexRun,
    DependencyRun,
    DependencyVulnerability,
    EngineeringDecision,
    IntelligenceRunStatus,
    RemediationAudit,
    RemediationPlan,
    RemediationPlanConflict,
    RemediationPlanLifecycleEvent,
    RemediationPlanRevision,
    RemediationPlanTask,
    RemediationPlanValidationGate,
    RemediationProposal,
    RemediationStrategy,
    RemediationValidation,
    Repository,
    RepositoryDependency,
    RepositoryFile,
    RepositorySnapshot,
    RootCauseCandidate,
)
from backend.app.services.intelligence import (
    CorrelationEngine,
    DecisionOutcome,
    EngineeringDecisionService,
    ImpactAnalysisService,
    IntelligenceExecutionMode,
    IntelligenceNormalizationPipeline,
    IntelligenceOrchestratorService,
    OrchestrationStageStatus,
    OverallOrchestrationStatus,
    PipelineExecutionOptions,
    PlanScope,
    PlanStatus,
    RemediationPlanService,
    RemediationStrategyService,
    RiskAssessmentService,
    RootCauseAnalyzer,
    StrategyActorContext,
    StrategyEligibilityTier,
    StrategySelectionStatus,
    StrategyStatus,
)
from backend.app.services.remediation.applier import SafePatchApplier
from backend.app.services.remediation.service import RemediationService
from backend.app.services.remediation.validator import PatchValidator
from backend.app.workers.job_worker import JobWorker


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_analyzed_snapshot(db, *, name_prefix: str = "orch-pipe"):
    now = datetime.now(timezone.utc)
    repo = Repository(
        id=str(uuid.uuid4()),
        name=f"{name_prefix}-{uuid.uuid4().hex[:6]}",
        source_type="local",
        source_identifier=f"/workspace/{name_prefix}-{uuid.uuid4().hex[:6]}",
        status="completed",
    )
    snap = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        status="completed",
        branch="main",
        commit_sha=f"sha-{uuid.uuid4().hex[:8]}",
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
    )
    rf2 = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="src/api.py",
        file_name="api.py",
        extension=".py",
        language="Python",
        category="source",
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
        category="SECURITY",
        severity="CRITICAL",
        confidence="HIGH",
        title="Eval usage in auth",
        description="Dynamic evaluation creates execution risk.",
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


def _select_one_strategy_per_decision(db, repo_id: str, snapshot_id: str):
    strat_svc = RemediationStrategyService(db)
    reviewer = StrategyActorContext(actor_id="reviewer:alice", actor_type="human")
    all_strats = list(
        db.scalars(
            select(RemediationStrategy)
            .where(
                RemediationStrategy.repository_id == repo_id,
                RemediationStrategy.snapshot_id == snapshot_id,
                RemediationStrategy.status == StrategyStatus.ACTIVE.value,
                RemediationStrategy.eligibility_tier != StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
            )
            .order_by(RemediationStrategy.recommendation_rank.asc(), RemediationStrategy.id.asc())
        ).all()
    )
    seen = set()
    selected = []
    for s in all_strats:
        grp = (s.engineering_decision_id, s.selection_group_key)
        if grp not in seen:
            seen.add(grp)
            strat_svc.select_strategy(
                repo_id,
                snapshot_id,
                s.id,
                rationale="Selected for orchestration verification.",
                actor=reviewer,
            )
            selected.append(s.id)
    return selected


class _ExistingStaticStub(JobHandler):
    job_type = "analysis.static"
    is_idempotent = True
    requires_repository = True

    def execute(self, context: JobContext):
        return {"analysis_run_id": "preseeded-analysis", "snapshot_id": context.payload.get("snapshot_id")}


# ======================================================================
# 1. Execution Modes, Selection Safety & Provenance Preservation
# ======================================================================


def test_execution_modes_preserve_boundaries_and_never_auto_select(db_session):
    repo, snap = _seed_analyzed_snapshot(db_session)
    orch = IntelligenceOrchestratorService(db_session)

    # 1. intelligence_only -> skips decision, strategy, planning
    res_intel = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.INTELLIGENCE_ONLY),
    )
    assert res_intel.overall_status == OverallOrchestrationStatus.COMPLETED
    assert res_intel.intelligence_stage.status == OrchestrationStageStatus.COMPLETED
    assert res_intel.decision_stage.status == OrchestrationStageStatus.SKIPPED
    assert res_intel.strategy_stage.status == OrchestrationStageStatus.SKIPPED
    assert res_intel.planning_stage.status == OrchestrationStageStatus.SKIPPED
    assert len(db_session.scalars(select(EngineeringDecision)).all()) == 0
    assert len(db_session.scalars(select(RemediationStrategy)).all()) == 0
    assert len(db_session.scalars(select(RemediationPlan)).all()) == 0

    # 2. strategy_enabled -> generates decisions + candidate strategies, NEVER auto-selects or plans!
    res_strat = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.STRATEGY_ENABLED),
    )
    assert res_strat.overall_status == OverallOrchestrationStatus.COMPLETED
    assert res_strat.decision_stage.status == OrchestrationStageStatus.COMPLETED
    assert res_strat.strategy_stage.status == OrchestrationStageStatus.COMPLETED
    assert res_strat.planning_stage.status == OrchestrationStageStatus.SKIPPED
    assert len(res_strat.decision_refs) >= 1
    assert len(res_strat.strategy_refs) >= 1
    assert all(
        s.selection_status != StrategySelectionStatus.SELECTED.value
        for s in res_strat.strategy_refs
    )
    assert len(db_session.scalars(select(RemediationPlan)).all()) == 0

    # 3. planning_enabled with zero selected strategies -> refuses to fabricate plans or auto-select
    res_unselected = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.PLANNING_ENABLED),
    )
    assert res_unselected.overall_status == OverallOrchestrationStatus.COMPLETED
    assert res_unselected.intelligence_stage.reused_existing is True
    assert res_unselected.decision_stage.reused_existing is True
    assert res_unselected.strategy_stage.reused_existing is True
    assert len(res_unselected.plan_refs) == 0
    assert any("awaiting explicit strategy selection" in w for w in res_unselected.warnings)

    # 4. Select eligible strategies explicitly -> planning_enabled composes single_decision plans + preserves human selections
    selected_ids = _select_one_strategy_per_decision(db_session, repo.id, snap.id)
    assert len(selected_ids) >= 1

    res_plan = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.PLANNING_ENABLED),
    )
    assert res_plan.overall_status == OverallOrchestrationStatus.COMPLETED
    assert len(res_plan.plan_refs) >= 1
    assert all(p.plan_scope == PlanScope.SINGLE_DECISION.value for p in res_plan.plan_refs)
    assert all(p.idempotent_hit is False for p in res_plan.plan_refs)

    # 5. Re-running full_pipeline preserves prior human selections and reuses deterministic plans idempotently!
    res_full_retry = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.FULL_PIPELINE),
    )
    assert res_full_retry.overall_status == OverallOrchestrationStatus.COMPLETED
    assert res_full_retry.intelligence_stage.reused_existing is False
    assert all(p.idempotent_hit is True for p in res_full_retry.plan_refs)
    # Human selection preserved!
    db_strats = {
        s.id: s.selection_status
        for s in db_session.scalars(select(RemediationStrategy)).all()
    }
    for sid in selected_ids:
        assert db_strats[sid] == StrategySelectionStatus.SELECTED.value

    # 6. Explicit snapshot_bundle composition combines eligible selected strategies & records provenance
    res_bundle = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(
            execution_mode=IntelligenceExecutionMode.PLANNING_ENABLED,
            plan_scope=PlanScope.SNAPSHOT_BUNDLE,
        ),
    )
    assert res_bundle.overall_status == OverallOrchestrationStatus.COMPLETED
    assert len(res_bundle.plan_refs) == 1
    bundle_ref = res_bundle.plan_refs[0]
    assert bundle_ref.plan_scope == PlanScope.SNAPSHOT_BUNDLE.value
    assert set(bundle_ref.selected_strategy_ids) == set(selected_ids)


# ======================================================================
# 2. Decision Posture & Blocked-Plan Persistence Handling
# ======================================================================


def test_orchestrator_handles_no_action_rejected_and_blocked_plans_safely(db_session):
    repo, snap = _seed_analyzed_snapshot(db_session, name_prefix="posture-orch")
    orch = IntelligenceOrchestratorService(db_session)

    # Run through strategy stage first
    orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.STRATEGY_ENABLED),
    )
    decs = list(
        db_session.scalars(
            select(EngineeringDecision).order_by(EngineeringDecision.id.asc())
        ).all()
    )
    assert len(decs) >= 2

    # Mark first decision 'no_action', keep second decision with investigation/action
    decs[0].decision_outcome = DecisionOutcome.NO_ACTION.value
    # Force an explicitly rejected strategy + mark two strategies in same group selected? (Blocked by DB index!)
    # Instead select an INVESTIGATION_FIRST strategy for decs[1] so its composed plan is persisted with REQUIRES_INVESTIGATION / or select a valid one and verify no_action is excluded!
    db_session.commit()

    strat_svc = RemediationStrategyService(db_session)
    reviewer = StrategyActorContext(actor_id="reviewer:bob", actor_type="human")

    # Select one eligible strategy on decs[1]
    d1_strats = list(
        db_session.scalars(
            select(RemediationStrategy).where(
                RemediationStrategy.engineering_decision_id == decs[1].id,
                RemediationStrategy.eligibility_tier != StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
            )
        ).all()
    )
    if d1_strats:
        strat_svc.select_strategy(repo.id, snap.id, d1_strats[0].id, rationale="Pick", actor=reviewer)

    # Verify orchestrator skips decs[0] (no_action) without error & excludes rejected strategies
    res = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.PLANNING_ENABLED),
    )
    assert res.overall_status == OverallOrchestrationStatus.COMPLETED
    assert any("no_action" in w for w in res.warnings)
    for p in res.plan_refs:
        assert decs[0].id not in p.engineering_decision_ids
        assert p.plan_id


# ======================================================================
# 3. Failure Isolation, Partial Completion & Safe Retries
# ======================================================================


def test_failure_isolation_partial_completion_and_idempotent_retry(db_session, monkeypatch):
    repo, snap = _seed_analyzed_snapshot(db_session, name_prefix="fail-iso")
    orch = IntelligenceOrchestratorService(db_session)

    # Pre-seed through strategy selection so planning executes cleanly when not failing
    orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.STRATEGY_ENABLED),
    )
    _select_one_strategy_per_decision(db_session, repo.id, snap.id)

    # Case A: Inject failure in Phase 5.5.1 EngineeringDecisionService
    orig_eval_dec = EngineeringDecisionService.evaluate_snapshot

    def _fail_decision(*args, **kwargs):
        raise RuntimeError("Simulated decision engine outage")

    monkeypatch.setattr(EngineeringDecisionService, "evaluate_snapshot", _fail_decision)
    res_dec_fail = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.FULL_PIPELINE),
    )
    assert res_dec_fail.overall_status == OverallOrchestrationStatus.PARTIALLY_COMPLETED
    assert res_dec_fail.intelligence_stage.status == OrchestrationStageStatus.COMPLETED
    assert res_dec_fail.decision_stage.status == OrchestrationStageStatus.FAILED
    assert res_dec_fail.strategy_stage.status == OrchestrationStageStatus.SKIPPED
    assert res_dec_fail.planning_stage.status == OrchestrationStageStatus.SKIPPED
    monkeypatch.setattr(EngineeringDecisionService, "evaluate_snapshot", orig_eval_dec)

    # Case B: Inject failure in Phase 5.5.3 RemediationPlanService.compose_and_persist
    orig_compose = RemediationPlanService.compose_and_persist

    def _fail_plan(*args, **kwargs):
        raise RuntimeError("Simulated planning DB failure")

    monkeypatch.setattr(RemediationPlanService, "compose_and_persist", _fail_plan)
    res_plan_fail = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.FULL_PIPELINE),
    )
    assert res_plan_fail.overall_status == OverallOrchestrationStatus.PARTIALLY_COMPLETED
    assert res_plan_fail.partial_completion is True
    assert res_plan_fail.intelligence_stage.status == OrchestrationStageStatus.COMPLETED
    assert res_plan_fail.decision_stage.status == OrchestrationStageStatus.COMPLETED
    assert res_plan_fail.strategy_stage.status == OrchestrationStageStatus.COMPLETED
    assert res_plan_fail.planning_stage.status == OrchestrationStageStatus.FAILED
    assert len(db_session.scalars(select(RemediationPlan)).all()) == 0
    monkeypatch.setattr(RemediationPlanService, "compose_and_persist", orig_compose)

    # Safe retry succeeds cleanly and reuses upstream deterministic outputs without duplication
    dec_count_before = len(db_session.scalars(select(EngineeringDecision)).all())
    strat_count_before = len(db_session.scalars(select(RemediationStrategy)).all())

    res_recovered = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.FULL_PIPELINE),
        retry_count=1,
    )
    assert res_recovered.overall_status == OverallOrchestrationStatus.COMPLETED
    assert res_recovered.planning_stage.status == OrchestrationStageStatus.COMPLETED
    assert len(res_recovered.plan_refs) >= 1
    assert len(db_session.scalars(select(EngineeringDecision)).all()) == dec_count_before
    assert len(db_session.scalars(select(RemediationStrategy)).all()) == strat_count_before


# ======================================================================
# 4. Async JobWorker + RepositoryIntelligenceRun + Pipeline Retry + API
# ======================================================================


def test_async_worker_run_materializes_strategy_mode_and_retries_downstream_failure(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "orch_async.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    reg = JobHandlerRegistry()
    reg.register(_ExistingStaticStub())

    with SessionLocal() as db:
        repo, snap = _seed_analyzed_snapshot(db, name_prefix="async-orch")
        repo_id, snap_id = repo.id, snap.id
        orch = IntelligenceOrchestratorService(db, registry=reg)

        # Fail strategy persistence during initial run reconciliation
        orig_strat_eval = RemediationStrategyService.evaluate_and_persist

        def _boom_strat(*args, **kwargs):
            raise RuntimeError("Transient strategy failure")

        monkeypatch.setattr(RemediationStrategyService, "evaluate_and_persist", _boom_strat)

        run = orch.create_intelligence_run(
            repo.id,
            capabilities=["analysis.static"],
            snapshot_id=snap.id,
            execution_mode=IntelligenceExecutionMode.STRATEGY_ENABLED,
        )
        worker = JobWorker(session_factory=SessionLocal, registry=reg, worker_id="test-w1", heartbeat_interval_seconds=0)
        assert len(worker.run_pending(max_jobs=5)) >= 1

        db.expire_all()
        settled = orch.get_run(run.id)
        assert settled.status == IntelligenceRunStatus.PARTIALLY_SUCCEEDED.value
        assert settled.error_code == "PARTIAL_INTELLIGENCE_FAILURE"
        pipe_meta = settled.summary_json["pipeline_orchestration"]
        assert pipe_meta["overall_status"] == OverallOrchestrationStatus.PARTIALLY_COMPLETED.value
        assert pipe_meta["strategy_stage"]["status"] == OrchestrationStageStatus.FAILED.value

        # Restore strategy service & retry downstream stage without rerunning child analysis job!
        monkeypatch.setattr(RemediationStrategyService, "evaluate_and_persist", orig_strat_eval)
        retried = orch.retry_failed_steps(run.id)
        assert retried.status == IntelligenceRunStatus.SUCCEEDED.value
        pipe_after = retried.summary_json["pipeline_orchestration"]
        assert pipe_after["overall_status"] == OverallOrchestrationStatus.COMPLETED.value
        assert pipe_after["retry_count"] == 1
        assert len(pipe_after["strategy_refs"]) >= 1

    # Verify API schema validation catches invalid plan_scope / snapshot_bundle_decision_ids cleanly with 422
    def _override_get_db():
        with SessionLocal() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            bad_resp = client.post(
                f"/api/v1/repositories/{repo_id}/intelligence-runs",
                json={
                    "capabilities": ["analysis.static"],
                    "snapshot_id": snap_id,
                    "execution_mode": "planning_enabled",
                    "plan_scope": "single_decision",
                    "snapshot_bundle_decision_ids": ["dec-1"],
                },
            )
            assert bad_resp.status_code == 422
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


# ======================================================================
# 5. Strict Safety Boundaries & Timed End-to-End Pipeline Performance
# ======================================================================


def test_orchestrator_never_executes_phase7_or_touches_files_and_measures_latency(db_session, monkeypatch):
    repo, snap = _seed_analyzed_snapshot(db_session, name_prefix="safety-perf")
    orch = IntelligenceOrchestratorService(db_session)

    # First run strategy evaluation + select strategies
    orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.STRATEGY_ENABLED),
    )
    _select_one_strategy_per_decision(db_session, repo.id, snap.id)

    def _forbid(*args, **kwargs):
        raise AssertionError("Orchestrator must never invoke Phase 7 execution or patch application!")

    monkeypatch.setattr(PatchValidator, "validate", _forbid)
    monkeypatch.setattr(SafePatchApplier, "apply_patch", _forbid)
    monkeypatch.setattr(RemediationService, "create_proposal", _forbid)
    monkeypatch.setattr(RemediationService, "apply_proposal", _forbid)

    t0 = time.perf_counter()
    res = orch.orchestrate_snapshot(
        repo.id,
        snap.id,
        options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.FULL_PIPELINE),
    )
    wall_ms = (time.perf_counter() - t0) * 1000.0

    assert res.execution_authorized is False
    assert res.overall_status == OverallOrchestrationStatus.COMPLETED
    assert len(db_session.scalars(select(RemediationProposal)).all()) == 0
    assert len(db_session.scalars(select(RemediationValidation)).all()) == 0
    assert len(db_session.scalars(select(RemediationAudit)).all()) == 0
    print(
        f"\n[ORCH_PERF] total={res.duration_ms:.2f}ms wall={wall_ms:.2f}ms "
        f"intel={res.intelligence_stage.duration_ms:.2f}ms "
        f"decision={res.decision_stage.duration_ms:.2f}ms "
        f"strategy={res.strategy_stage.duration_ms:.2f}ms "
        f"planning={res.planning_stage.duration_ms:.2f}ms"
    )
