"""Live PostgreSQL 16 Migration, Concurrency & Constraint Tests for Phase 5.5.3c/5.5.3d."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import threading
import time
from typing import List
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker

from backend.app.core.exceptions import ConflictError
from backend.app.models import (
    AnalysisFinding,
    AnalysisRun,
    RemediationPlan,
    RemediationPlanConflict,
    RemediationPlanDecision,
    RemediationPlanGateEvent,
    RemediationPlanLifecycleEvent,
    RemediationPlanReadinessFinding,
    RemediationPlanRevision,
    RemediationPlanStrategy,
    RemediationPlanTask,
    RemediationPlanTaskDependency,
    RemediationPlanTaskLifecycleEvent,
    RemediationPlanValidationGate,
    RemediationStrategy,
    Repository,
    RepositoryFile,
    RepositorySnapshot,
)
from backend.app.services.intelligence import (
    CorrelationEngine,
    DEFAULT_PLAN_TASK_CATALOG,
    EngineeringDecisionService,
    ImpactAnalysisService,
    IntelligenceNormalizationPipeline,
    PlanActorContext,
    PlanApprovalAttestation,
    PlanComposer,
    PlanCompositionInput,
    PlanGateStatus,
    PlanScope,
    PlanStatus,
    PlanTaskCatalog,
    PlanTaskStatus,
    RemediationPlanService,
    RemediationStrategyService,
    RiskAssessmentService,
    RootCauseAnalyzer,
    StrategyActorContext,
    StrategyEligibilityTier,
    StrategyStatus,
    TaskCompletionAttestation,
    TrustedValidationEvidence,
)
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available

pytestmark = pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)


@pytest.fixture
def pg_plan_session_factory():
    engine = create_engine(POSTGRES_TEST_URL, pool_pre_ping=True, pool_size=16, max_overflow=16)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    created_repo_ids: List[str] = []
    yield SessionFactory, created_repo_ids

    with SessionFactory() as db:
        for rid in created_repo_ids:
            db.query(RemediationPlanGateEvent).filter(RemediationPlanGateEvent.repository_id == rid).delete()
            db.query(RemediationPlanTaskLifecycleEvent).filter(RemediationPlanTaskLifecycleEvent.repository_id == rid).delete()
            db.query(RemediationPlanLifecycleEvent).filter(RemediationPlanLifecycleEvent.repository_id == rid).delete()
            db.query(RemediationPlanReadinessFinding).filter(RemediationPlanReadinessFinding.repository_id == rid).delete()
            db.query(RemediationPlanConflict).filter(RemediationPlanConflict.repository_id == rid).delete()
            db.query(RemediationPlanValidationGate).filter(RemediationPlanValidationGate.repository_id == rid).delete()
            db.query(RemediationPlanTaskDependency).filter(RemediationPlanTaskDependency.repository_id == rid).delete()
            db.query(RemediationPlanTask).filter(RemediationPlanTask.repository_id == rid).delete()
            db.query(RemediationPlanStrategy).filter(RemediationPlanStrategy.repository_id == rid).delete()
            db.query(RemediationPlanDecision).filter(RemediationPlanDecision.repository_id == rid).delete()
            db.query(RemediationPlanRevision).filter(RemediationPlanRevision.repository_id == rid).delete()
            db.query(RemediationPlan).filter(RemediationPlan.repository_id == rid).delete()
            repo = db.get(Repository, rid)
            if repo is not None:
                db.delete(repo)
        db.commit()
    engine.dispose()


def _seed_pg_plan_snapshot(SessionFactory, created_repo_ids: List[str]):
    now = datetime.now(timezone.utc)
    with SessionFactory() as db:
        repo = Repository(
            id=str(uuid.uuid4()),
            name=f"pg-plan-{uuid.uuid4().hex[:6]}",
            source_type="local",
            source_identifier=f"/workspace/pg-plan-{uuid.uuid4().hex[:6]}",
            status="completed",
        )
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            status="completed",
            branch="main",
            commit_sha="pg553d",
            started_at=now,
            completed_at=now,
            file_count=1,
            source_file_count=1,
            total_lines_of_code=45,
        )
        rf = RepositoryFile(
            id=str(uuid.uuid4()),
            snapshot_id=snap.id,
            relative_path="src/auth.py",
            file_name="auth.py",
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
        f1 = AnalysisFinding(
            id=str(uuid.uuid4()),
            analysis_run_id=arun.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            rule_id="PYSEC001",
            rule_name="Eval",
            category="SECURITY",
            severity="CRITICAL",
            confidence="HIGH",
            title="Eval",
            description="Eval",
            file_path="src/auth.py",
            start_line=10,
            evidence_summary="eval(x)",
            fingerprint=f"fp-{uuid.uuid4().hex}",
        )
        db.add_all([repo, snap, rf, arun, f1])
        db.commit()
        created_repo_ids.append(repo.id)

        IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
        CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True)
        RootCauseAnalyzer(db).analyze_snapshot(repo.id, snap.id, persist=True)
        ImpactAnalysisService(db).analyze_snapshot(repo.id, snap.id, persist=True)
        RiskAssessmentService(db).assess_snapshot(repo.id, snap.id, persist=True)
        EngineeringDecisionService(db).evaluate_snapshot(repo.id, snap.id, persist=True)
        ss = RemediationStrategyService(db)
        ss.evaluate_and_persist(repo.id, snap.id, persist=True)

        s = db.scalar(
            select(RemediationStrategy)
            .where(
                RemediationStrategy.repository_id == repo.id,
                RemediationStrategy.snapshot_id == snap.id,
                RemediationStrategy.status == StrategyStatus.ACTIVE.value,
                RemediationStrategy.eligibility_tier != StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
                RemediationStrategy.requires_code_modification.is_(True),
            )
            .order_by(RemediationStrategy.recommendation_rank.asc())
        )
        ss.select_strategy(
            repo.id,
            snap.id,
            s.id,
            rationale="PG test selection",
            actor=StrategyActorContext(actor_id="pg:tester", actor_type="human"),
        )
        return repo.id, snap.id, s.id


def test_pg_alembic_0019_upgrade_populated_downgrade_reupgrade():
    repo_root = Path(__file__).resolve().parent.parent.parent
    cfg = Config(str(repo_root / "backend" / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", POSTGRES_TEST_URL)

    command.upgrade(cfg, "0019_2_0_phase5_5_3d")
    eng = create_engine(POSTGRES_TEST_URL)
    insp = inspect(eng)
    assert "remediation_plans" in insp.get_table_names()
    assert "remediation_plan_revisions" in insp.get_table_names()

    # Verify native JSONB columns on PostgreSQL 16
    rev_cols = {c["name"]: str(c["type"]).upper() for c in insp.get_columns("remediation_plan_revisions")}
    assert "JSONB" in rev_cols["task_spec_snapshot_json"]
    eng.dispose()

    command.downgrade(cfg, "0017_2_0_phase5_5_2")
    command.upgrade(cfg, "0019_2_0_phase5_5_3d")
    command.upgrade(cfg, "head")


def test_pg_plan_concurrent_creation_revisions_and_lifecycle_races(pg_plan_session_factory):
    SessionFactory, created_repo_ids = pg_plan_session_factory
    repo_id, snap_id, strat_id = _seed_pg_plan_snapshot(SessionFactory, created_repo_ids)

    # 1. 4 concurrent equivalent compose_and_persist workers -> single plan family & revision
    barrier = threading.Barrier(4, timeout=10.0)

    def _create_worker(_i: int):
        barrier.wait()
        with SessionFactory() as db:
            return RemediationPlanService(db).compose_and_persist(
                repo_id, snap_id, selected_strategy_ids=[strat_id]
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_create_worker, range(4)))

    assert len({r.plan_id for r in results}) == 1
    assert len({r.revision_id for r in results}) == 1
    plan_id = results[0].plan_id

    # 2. Concurrent revision creation with optimistic expected_plan_version -> strictly one succeeds
    with SessionFactory() as db:
        svc = RemediationPlanService(db)
        plan, rev = svc.get_plan(repo_id, snap_id, plan_id)
        base_ver = plan.version_number

    rev_barrier = threading.Barrier(2, timeout=10.0)

    def _rev_worker(idx: int):
        rev_barrier.wait()
        with SessionFactory() as db:
            try:
                RemediationPlanService(db).create_revision(
                    repo_id,
                    snap_id,
                    plan_id,
                    revision_reason=f"Concurrent replan worker {idx}",
                    expected_plan_version=base_ver,
                )
                return "ok"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        rev_outcomes = list(pool.map(_rev_worker, range(2)))
    assert sorted(rev_outcomes) == ["conflict", "ok"]

    # 3. Concurrent plan approval race & concurrent task start/cancel race & concurrent gate pass race
    with SessionFactory() as db:
        svc = RemediationPlanService(db)
        plan, rev = svc.get_plan(repo_id, snap_id, plan_id)
        tasks = svc.list_tasks(repo.id if False else repo_id, snap_id, rev.id)
        gates = svc.list_validation_gates(repo_id, snap_id, rev.id)
        task0 = tasks[0]
        gate0 = gates[0]
        human = PlanActorContext(actor_id="pg:reviewer", actor_type="human")

    app_barrier = threading.Barrier(2, timeout=10.0)

    def _approve_worker(idx: int):
        app_barrier.wait()
        with SessionFactory() as db:
            try:
                RemediationPlanService(db).transition_plan_status(
                    repo_id,
                    snap_id,
                    plan_id,
                    new_status=PlanStatus.APPROVED,
                    reason=f"Approve worker {idx}",
                    actor=human,
                    expected_version=plan.version_number,
                    approval_attestation=PlanApprovalAttestation(
                        approver=human, rationale=f"Approval {idx}"
                    ),
                )
                return "ok"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(_approve_worker, range(2))) == ["conflict", "ok"]

    t_barrier = threading.Barrier(2, timeout=10.0)

    def _task_worker(idx: int):
        t_barrier.wait()
        with SessionFactory() as db:
            try:
                target_st = PlanTaskStatus.IN_PROGRESS if idx == 0 else PlanTaskStatus.CANCELLED
                RemediationPlanService(db).transition_task_status(
                    repo_id,
                    snap_id,
                    task0.id,
                    new_status=target_st,
                    reason=f"Task race {idx}",
                    actor=human,
                    expected_version=task0.version_number,
                )
                return "ok"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(_task_worker, range(2))) == ["conflict", "ok"]

    g_barrier = threading.Barrier(2, timeout=10.0)

    def _gate_worker(idx: int):
        g_barrier.wait()
        with SessionFactory() as db:
            try:
                RemediationPlanService(db).transition_gate_status(
                    repo_id,
                    snap_id,
                    gate0.id,
                    new_status=PlanGateStatus.PASSED,
                    reason=f"Gate worker {idx}",
                    actor=human,
                    expected_version=gate0.version_number,
                    validation_evidence=TrustedValidationEvidence(
                        evidence_source="test_runner",
                        evidence_record_id=f"pg-run-{idx}",
                        verification_digest="e" * 64,
                        verified_by_actor_id=f"ci:worker-{idx}",
                        verified_at=datetime.now(timezone.utc),
                        summary="PG concurrent verification.",
                    ),
                )
                return "ok"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(_gate_worker, range(2))) == ["conflict", "ok"]
