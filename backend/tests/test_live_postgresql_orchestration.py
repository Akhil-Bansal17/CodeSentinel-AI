"""Live PostgreSQL 16 Concurrency & Idempotency Tests for Phase 5.5.4 Orchestration."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import threading
from typing import List
import uuid

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from backend.app.models import (
    AnalysisFinding,
    AnalysisRun,
    EngineeringDecision,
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
    IntelligenceExecutionMode,
    IntelligenceOrchestratorService,
    OverallOrchestrationStatus,
    PipelineExecutionOptions,
    RemediationStrategyService,
    StrategyActorContext,
    StrategyEligibilityTier,
    StrategyStatus,
)
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available

pytestmark = pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)


@pytest.fixture
def pg_orch_session_factory():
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


def _seed_pg_snapshot_with_selection(SessionFactory, created_repo_ids: List[str]):
    now = datetime.now(timezone.utc)
    with SessionFactory() as db:
        repo = Repository(
            id=str(uuid.uuid4()),
            name=f"pg-orch-{uuid.uuid4().hex[:6]}",
            source_type="local",
            source_identifier=f"/workspace/pg-orch-{uuid.uuid4().hex[:6]}",
            status="completed",
        )
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            status="completed",
            branch="main",
            commit_sha="pg554",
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

        orch = IntelligenceOrchestratorService(db)
        orch.orchestrate_snapshot(
            repo.id,
            snap.id,
            options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.STRATEGY_ENABLED),
        )
        ss = RemediationStrategyService(db)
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
            rationale="PG orchestration selection",
            actor=StrategyActorContext(actor_id="pg:reviewer", actor_type="human"),
        )
        return repo.id, snap.id


def test_pg_concurrent_full_pipeline_orchestration_no_duplicates(pg_orch_session_factory):
    SessionFactory, created_repo_ids = pg_orch_session_factory
    repo_id, snap_id = _seed_pg_snapshot_with_selection(SessionFactory, created_repo_ids)

    barrier = threading.Barrier(4, timeout=10.0)

    def _worker(_idx: int):
        barrier.wait()
        with SessionFactory() as db:
            return IntelligenceOrchestratorService(db).orchestrate_snapshot(
                repo_id,
                snap_id,
                options=PipelineExecutionOptions(execution_mode=IntelligenceExecutionMode.FULL_PIPELINE),
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_worker, range(4)))

    assert all(r.overall_status == OverallOrchestrationStatus.COMPLETED for r in results)
    plan_id_sets = {tuple(p.plan_id for p in r.plan_refs) for r in results}
    rev_id_sets = {tuple(p.revision_id for p in r.plan_refs) for r in results}
    assert len(plan_id_sets) == 1
    assert len(rev_id_sets) == 1

    with SessionFactory() as db:
        decs_cnt = db.scalar(
            select(func.count(EngineeringDecision.id)).where(
                EngineeringDecision.repository_id == repo_id,
                EngineeringDecision.snapshot_id == snap_id,
            )
        )
        plans_cnt = db.scalar(
            select(func.count(RemediationPlan.id)).where(
                RemediationPlan.repository_id == repo_id,
                RemediationPlan.snapshot_id == snap_id,
            )
        )
        revs_cnt = db.scalar(
            select(func.count(RemediationPlanRevision.id)).where(
                RemediationPlanRevision.repository_id == repo_id,
                RemediationPlanRevision.snapshot_id == snap_id,
            )
        )
        assert decs_cnt == len(results[0].decision_refs)
        assert plans_cnt == len(results[0].plan_refs)
        assert revs_cnt == len(results[0].plan_refs)
