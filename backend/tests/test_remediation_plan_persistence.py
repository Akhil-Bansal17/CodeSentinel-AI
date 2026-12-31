"""Comprehensive Persistence, Migration, Concurrency, Carry-Over & Boundary Tests (Phase 5.5.3c)."""

from datetime import datetime, timezone
from pathlib import Path
import time
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.exceptions import ConflictError, EntityValidationError, NotFoundError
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
    RemediationAudit,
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
    RemediationProposal,
    RemediationStrategy,
    RemediationValidation,
    Repository,
    RepositoryDependency,
    RepositoryFile,
    RepositorySnapshot,
)
from backend.app.services.intelligence import (
    CorrelationEngine,
    EngineeringDecisionService,
    ImpactAnalysisService,
    IntelligenceNormalizationPipeline,
    PlanActorContext,
    PlanApprovalAttestation,
    PlanComposer,
    PlanCompositionInput,
    PlanGateCategory,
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
    StrategyCategory,
    StrategyEligibilityTier,
    StrategySelectionStatus,
    StrategyStatus,
    TaskCompletionAttestation,
    TrustedValidationEvidence,
    DEFAULT_PLAN_TASK_CATALOG,
)
from backend.app.services.intelligence.plan_contracts import GateRequirementLevel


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


def _seed_snapshot_with_selected_strategies(db, *, name_prefix: str = "plan-repo"):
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
        total_lines_of_code=120,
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
        advisory_id="GHSA-553c",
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

    IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
    CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True)
    RootCauseAnalyzer(db).analyze_snapshot(repo.id, snap.id, persist=True)
    ImpactAnalysisService(db).analyze_snapshot(repo.id, snap.id, persist=True)
    RiskAssessmentService(db).assess_snapshot(repo.id, snap.id, persist=True)
    EngineeringDecisionService(db).evaluate_snapshot(repo.id, snap.id, persist=True)
    strat_svc = RemediationStrategyService(db)
    strat_svc.evaluate_and_persist(repo.id, snap.id, persist=True)

    # Select one viable strategy per unique (decision_id, selection_group_key)
    all_strats = list(
        db.scalars(
            select(RemediationStrategy)
            .where(
                RemediationStrategy.repository_id == repo.id,
                RemediationStrategy.snapshot_id == snap.id,
                RemediationStrategy.status == StrategyStatus.ACTIVE.value,
                RemediationStrategy.eligibility_tier != StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
            )
            .order_by(RemediationStrategy.recommendation_rank.asc(), RemediationStrategy.id.asc())
        ).all()
    )
    selected_ids = []
    seen_groups = set()
    reviewer = StrategyActorContext(actor_id="reviewer:alice", actor_type="human")
    for s in all_strats:
        grp = (s.engineering_decision_id, s.selection_group_key)
        if grp not in seen_groups:
            seen_groups.add(grp)
            strat_svc.select_strategy(
                repo.id,
                snap.id,
                s.id,
                rationale="Selected for planning test.",
                actor=reviewer,
            )
            selected_ids.append(s.id)

    db.expire_all()
    selected = list(
        db.scalars(
            select(RemediationStrategy)
            .where(RemediationStrategy.id.in_(selected_ids))
            .order_by(RemediationStrategy.engineering_decision_id.asc(), RemediationStrategy.id.asc())
        ).all()
    )
    return repo, snap, selected


def _mk_trusted_evidence(actor_id: str = "ci:github-actions") -> TrustedValidationEvidence:
    return TrustedValidationEvidence(
        evidence_source="test_runner",
        evidence_record_id=f"run-{uuid.uuid4().hex[:10]}",
        verification_digest="d" * 64,
        verified_by_actor_id=actor_id,
        verified_at=datetime.now(timezone.utc),
        summary="Verified unit and regression suite passed cleanly.",
    )


# ======================================================================
# 1. Migration Upgrade / Downgrade / Re-Upgrade Verification
# ======================================================================


def test_alembic_0019_upgrade_populated_downgrade_reupgrade_sqlite(tmp_path: Path):
    db_file = tmp_path / "alembic_553d.db"
    repo_root = Path(__file__).resolve().parent.parent.parent
    ini_path = repo_root / "backend" / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    # Upgrade to previous head 0017_2_0_phase5_5_2 and seed pre-existing repo row
    command.upgrade(cfg, "0017_2_0_phase5_5_2")
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    insp = inspect(eng)
    assert "remediation_strategies" in insp.get_table_names()
    assert "remediation_plans" not in insp.get_table_names()
    now_iso = datetime.now(timezone.utc).isoformat()
    pre_repo_id = str(uuid.uuid4())
    with eng.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO repositories (id, name, source_type, source_identifier, status, created_at, updated_at) "
                "VALUES (:id, 'populated-repo', 'local', '/tmp/pop', 'completed', :ts, :ts)"
            ),
            {"id": pre_repo_id, "ts": now_iso},
        )
    eng.dispose()

    # Upgrade 0017 -> 0018 -> 0019 head and repeat idempotently
    command.upgrade(cfg, "0018_2_0_phase5_5_3")
    command.upgrade(cfg, "0019_2_0_phase5_5_3d")
    command.upgrade(cfg, "head")
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    insp = inspect(eng)
    expected_tables = {
        "remediation_plans",
        "remediation_plan_revisions",
        "remediation_plan_decisions",
        "remediation_plan_strategies",
        "remediation_plan_tasks",
        "remediation_plan_task_dependencies",
        "remediation_plan_validation_gates",
        "remediation_plan_conflicts",
        "remediation_plan_readiness_findings",
        "remediation_plan_lifecycle_events",
        "remediation_plan_task_lifecycle_events",
        "remediation_plan_gate_events",
    }
    assert expected_tables.issubset(set(insp.get_table_names()))
    with eng.connect() as conn:
        row_cnt = conn.execute(
            text("SELECT COUNT(*) FROM repositories WHERE id = :id"),
            {"id": pre_repo_id},
        ).scalar_one()
        assert row_cnt == 1
    eng.dispose()

    # Downgrade cleanly back to 0018 -> 0017 preserving existing populated repository
    command.downgrade(cfg, "0017_2_0_phase5_5_2")
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    insp = inspect(eng)
    assert expected_tables.isdisjoint(set(insp.get_table_names()))
    with eng.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM repositories WHERE id = :id"), {"id": pre_repo_id}).scalar_one() == 1
    eng.dispose()

    # Re-upgrade cleanly to 0019
    command.upgrade(cfg, "0019_2_0_phase5_5_3d")
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    insp = inspect(eng)
    assert expected_tables.issubset(set(insp.get_table_names()))
    eng.dispose()


# ======================================================================
# 2. Persistence, Idempotency, Immutability & Cross-Scope Ownership
# ======================================================================


def test_persist_plan_idempotency_digest_collision_and_isolation(db_session):
    repo, snap, selected = _seed_snapshot_with_selected_strategies(db_session)
    assert len(selected) >= 1

    dec_id = selected[0].engineering_decision_id
    dec_strats = [s for s in selected if s.engineering_decision_id == dec_id]

    svc = RemediationPlanService(db_session)
    res1 = svc.compose_and_persist(
        repo.id,
        snap.id,
        selected_strategy_ids=[s.id for s in dec_strats],
        plan_scope=PlanScope.SINGLE_DECISION,
    )
    assert res1.idempotent_hit is False
    assert res1.revision_number == 1
    assert res1.tasks_count >= 1
    assert res1.gates_count >= 1

    # Repeated composition produces exact idempotent hit without duplicating rows
    res2 = svc.compose_and_persist(
        repo.id,
        snap.id,
        selected_strategy_ids=[s.id for s in dec_strats],
        plan_scope=PlanScope.SINGLE_DECISION,
    )
    assert res2.idempotent_hit is True
    assert res2.plan_id == res1.plan_id
    assert res2.revision_id == res1.revision_id

    plan, rev = svc.get_plan(repo.id, snap.id, res1.plan_id)
    assert plan.execution_authorized is False
    assert plan.requires_human_approval is True
    assert rev.is_current is True
    assert len(svc.list_tasks(repo.id, snap.id, rev.id)) == res1.tasks_count
    assert len(svc.list_validation_gates(repo.id, snap.id, rev.id)) == res1.gates_count
    assert len(svc.list_lifecycle_events(repo.id, snap.id, plan.id)) == 1

    # Mutated specification under identical revision_identity_key MUST raise ConflictError
    comp_refs, _, _ = svc._load_strategy_inputs(
        repository_id=repo.id,
        snapshot_id=snap.id,
        strategy_ids=[s.id for s in dec_strats],
    )
    comp_inp = PlanCompositionInput(
        repository_id=repo.id,
        snapshot_id=snap.id,
        plan_scope=PlanScope.SINGLE_DECISION,
        engineering_decision_ids=(dec_id,),
        selected_strategy_ids=tuple(s.id for s in dec_strats),
        strategies=comp_refs,
    )
    comp_res, report = PlanComposer.compose(comp_inp)
    tampered_tasks = tuple(
        t.model_copy(update={"sequence_order": t.sequence_order + 50})
        for t in comp_res.plan.tasks
    )
    tampered_res = comp_res.model_copy(
        update={"plan": comp_res.plan.model_copy(update={"tasks": tampered_tasks})}
    )
    with pytest.raises(ConflictError, match="different specification digest"):
        svc.persist_composed_plan(tampered_res, report)

    # Cross-repo / cross-snapshot access rejected cleanly
    other_repo, other_snap, other_strats = _seed_snapshot_with_selected_strategies(
        db_session, name_prefix="other-repo"
    )
    with pytest.raises(NotFoundError):
        svc.get_plan(other_repo.id, other_snap.id, plan.id)
    with pytest.raises(EntityValidationError, match="violating target scope"):
        svc.compose_and_persist(
            repo.id,
            snap.id,
            selected_strategy_ids=[other_strats[0].id],
        )


def test_restrictive_cascade_prevents_audit_or_revision_deletion(db_session):
    repo, snap, selected = _seed_snapshot_with_selected_strategies(db_session)
    dec_id = selected[0].engineering_decision_id
    dec_strats = [s for s in selected if s.engineering_decision_id == dec_id]

    svc = RemediationPlanService(db_session)
    res = svc.compose_and_persist(
        repo.id,
        snap.id,
        selected_strategy_ids=[s.id for s in dec_strats],
    )
    plan, rev = svc.get_plan(repo.id, snap.id, res.plan_id)

    db_session.delete(rev)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    db_session.delete(plan)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


# ======================================================================
# 3. Lifecycle Safeguards, Trusted Evidence & Optimistic Locking
# ======================================================================


def test_lifecycle_guards_trusted_evidence_and_optimistic_concurrency(db_session):
    repo, snap, selected = _seed_snapshot_with_selected_strategies(db_session)
    # Pick a corrective action_required strategy so plan starts ready_for_review cleanly
    action_strat = next(
        s for s in selected if s.requires_code_modification
    )
    svc = RemediationPlanService(db_session)
    res = svc.compose_and_persist(
        repo.id,
        snap.id,
        selected_strategy_ids=[action_strat.id],
    )
    plan, rev = svc.get_plan(repo.id, snap.id, res.plan_id)
    tasks = svc.list_tasks(repo.id, snap.id, rev.id)
    gates = svc.list_validation_gates(repo.id, snap.id, rev.id)

    assert plan.status == PlanStatus.READY_FOR_REVIEW.value
    assert all(g.status == PlanGateStatus.PENDING.value for g in gates)

    # Cannot jump directly to completed or approve without attestation
    with pytest.raises(ConflictError, match="Invalid plan lifecycle transition"):
        svc.transition_plan_status(
            repo.id, snap.id, plan.id, new_status=PlanStatus.COMPLETED, reason="Bypass check"
        )
    with pytest.raises(EntityValidationError, match="PlanApprovalAttestation"):
        svc.transition_plan_status(
            repo.id, snap.id, plan.id, new_status=PlanStatus.APPROVED, reason="No attestation"
        )
    with pytest.raises(ValueError, match="system"):
        PlanApprovalAttestation(
            approver=PlanActorContext.system_default(),
            rationale="Automated self-approval must fail",
        )

    # Explicit non-system approval -> approved -> in_progress
    human_actor = PlanActorContext(actor_id="engineer:bob", actor_type="human")
    plan = svc.transition_plan_status(
        repo.id,
        snap.id,
        plan.id,
        new_status=PlanStatus.APPROVED,
        reason="Reviewed plan tasks and rollback specs.",
        actor=human_actor,
        expected_version=plan.version_number,
        approval_attestation=PlanApprovalAttestation(
            approver=human_actor,
            rationale="Approved for controlled execution workflow.",
        ),
    )
    # Stale expected_version MUST raise ConflictError
    with pytest.raises(ConflictError, match="Stale RemediationPlan version"):
        svc.transition_plan_status(
            repo.id,
            snap.id,
            plan.id,
            new_status=PlanStatus.IN_PROGRESS,
            reason="Stale caller",
            expected_version=1,
        )

    plan = svc.transition_plan_status(
        repo.id,
        snap.id,
        plan.id,
        new_status=PlanStatus.IN_PROGRESS,
        reason="Starting tracked work.",
        actor=human_actor,
        expected_version=plan.version_number,
    )

    # Plan cannot complete while tasks & required gates are unresolved
    with pytest.raises(ConflictError, match="remain unresolved"):
        svc.transition_plan_status(
            repo.id,
            snap.id,
            plan.id,
            new_status=PlanStatus.COMPLETED,
            reason="Premature complete",
        )

    # Gate cannot pass without trusted validation evidence or with system forgery
    first_gate = gates[0]
    with pytest.raises(EntityValidationError, match="TrustedValidationEvidence"):
        svc.transition_gate_status(
            repo.id,
            snap.id,
            first_gate.id,
            new_status=PlanGateStatus.PASSED,
            reason="Missing evidence",
        )
    with pytest.raises(ValueError, match="cannot issue trusted gate validation evidence"):
        TrustedValidationEvidence(
            evidence_source="test_runner",
            evidence_record_id="forged",
            verification_digest="f" * 64,
            verified_by_actor_id="system:plan_engine",
            verified_at=datetime.now(timezone.utc),
            summary="Forged engine evidence.",
        )

    # Pass all gates with trusted evidence; confirm duplicate passage is blocked
    for g in gates:
        ev = _mk_trusted_evidence()
        if g.gate_category == "manual_verification":
            ev = TrustedValidationEvidence(
                evidence_source="manual_attestation",
                evidence_record_id="manual-1",
                verification_digest="a" * 64,
                verified_by_actor_id="engineer:bob",
                verified_at=datetime.now(timezone.utc),
                summary="Manual review confirmed.",
            )
        updated_g = svc.transition_gate_status(
            repo.id,
            snap.id,
            g.id,
            new_status=PlanGateStatus.PASSED,
            reason="Verified gate criteria passed.",
            actor=human_actor,
            expected_version=g.version_number,
            validation_evidence=ev,
        )
        assert updated_g.status == PlanGateStatus.PASSED.value
        with pytest.raises(ConflictError, match="terminal state"):
            svc.transition_gate_status(
                repo.id,
                snap.id,
                g.id,
                new_status=PlanGateStatus.PASSED,
                reason="Duplicate passage forbidden.",
                validation_evidence=ev,
            )

    # Complete tasks cleanly requiring criteria attestation
    for t in tasks:
        t = svc.transition_task_status(
            repo.id,
            snap.id,
            t.id,
            new_status=PlanTaskStatus.IN_PROGRESS,
            reason="Starting task.",
            actor=human_actor,
            expected_version=t.version_number,
        )
        with pytest.raises(EntityValidationError, match="TaskCompletionAttestation"):
            svc.transition_task_status(
                repo.id,
                snap.id,
                t.id,
                new_status=PlanTaskStatus.COMPLETED,
                reason="Missing criteria attestation",
            )
        svc.transition_task_status(
            repo.id,
            snap.id,
            t.id,
            new_status=PlanTaskStatus.COMPLETED,
            reason="All completion criteria satisfied.",
            actor=human_actor,
            expected_version=t.version_number,
            completion_attestation=TaskCompletionAttestation(
                criteria_satisfied=tuple(t.completion_criteria_json),
                evidence_refs=("ev-test-1",),
                summary="Completed cleanly with gate evidence.",
            ),
        )

    plan = svc.transition_plan_status(
        repo.id,
        snap.id,
        plan.id,
        new_status=PlanStatus.COMPLETED,
        reason="All tasks completed and required gates verified.",
        actor=human_actor,
        expected_version=plan.version_number,
    )
    assert plan.status == PlanStatus.COMPLETED.value

    events = svc.list_lifecycle_events(repo.id, snap.id, plan.id)
    assert [e.new_state for e in events] == ["ready_for_review", "approved", "in_progress", "completed"]
    assert [e.sequence_no for e in events] == [1, 2, 3, 4]


# ======================================================================
# 4. Replanning, Historical Integrity & Conservative Carry-Over
# ======================================================================


def test_replanning_preserves_history_and_selectively_carries_over_verified_tasks(db_session):
    repo, snap, selected = _seed_snapshot_with_selected_strategies(db_session)
    # Use two complementary strategies on one decision or snapshot_bundle
    dec_id = selected[0].engineering_decision_id
    action_strat = next(s for s in selected if s.requires_code_modification)
    svc = RemediationPlanService(db_session)
    res1 = svc.compose_and_persist(
        repo.id,
        snap.id,
        selected_strategy_ids=[action_strat.id],
    )
    plan, rev1 = svc.get_plan(repo.id, snap.id, res1.plan_id)
    tasks_r1 = svc.list_tasks(repo.id, snap.id, rev1.id)
    gates_r1 = svc.list_validation_gates(repo.id, snap.id, rev1.id)
    human = PlanActorContext(actor_id="engineer:carol", actor_type="human")

    # Complete task 0 + pass all its required gates cleanly; leave task 0 eligible for carry-over
    t0 = svc.transition_task_status(
        repo.id, snap.id, tasks_r1[0].id,
        new_status=PlanTaskStatus.IN_PROGRESS, reason="Working", actor=human,
    )
    svc.transition_task_status(
        repo.id, snap.id, t0.id,
        new_status=PlanTaskStatus.COMPLETED, reason="Done", actor=human,
        completion_attestation=TaskCompletionAttestation(
            criteria_satisfied=tuple(t0.completion_criteria_json),
            evidence_refs=("ev-done",),
            summary="Verified fix ready.",
        ),
    )
    for g in gates_r1:
        svc.transition_gate_status(
            repo.id, snap.id, g.id,
            new_status=PlanGateStatus.PASSED,
            reason="CI green",
            actor=human,
            validation_evidence=_mk_trusted_evidence("ci:build-1"),
        )

    # Create Revision 2 adding another strategy from selected list if available, else same strategy with explicit replanning
    res2 = svc.create_revision(
        repo.id,
        snap.id,
        plan.id,
        revision_reason="Replanning revision 2 after verified completion of step 1.",
        actor=human,
        expected_plan_version=plan.version_number,
        carry_over_completed_tasks=True,
    )
    assert res2.revision_number == 2
    assert len(res2.carried_over_task_ids) == 1

    # Prior revision is preserved immutably and marked superseded
    old_rev = svc.get_plan_revision(repo.id, snap.id, rev1.id)
    assert old_rev.is_current is False
    assert old_rev.status == PlanStatus.SUPERSEDED.value
    assert old_rev.superseded_by_revision_id == res2.revision_id
    # Reactivating or mutating tasks on superseded revision MUST be blocked
    with pytest.raises(ConflictError, match="superseded"):
        svc.transition_task_status(
            repo.id, snap.id, tasks_r1[0].id,
            new_status=PlanTaskStatus.CANCELLED, reason="Mutate old revision",
        )

    # New revision carried-over task retains exact source attribution without claiming new execution
    tasks_r2 = svc.list_tasks(repo.id, snap.id, res2.revision_id)
    assert tasks_r2[0].status == PlanTaskStatus.COMPLETED.value
    assert tasks_r2[0].carried_over_from_revision_id == rev1.id
    assert tasks_r2[0].carried_over_from_task_id == tasks_r1[0].id
    assert "Carried over verified completion" in (tasks_r2[0].carry_over_reason or "")
    # Gates on revision 2 STILL reset to PENDING (gates are never silently carried forward!)
    gates_r2 = svc.list_validation_gates(repo.id, snap.id, res2.revision_id)
    assert all(g.status == PlanGateStatus.PENDING.value for g in gates_r2)

    # Verify carry-over is REFUSED when carry_over_completed_tasks=False or criteria changed
    res3 = svc.create_revision(
        repo.id,
        snap.id,
        plan.id,
        revision_reason="Fresh replanning without carry-over.",
        actor=human,
        carry_over_completed_tasks=False,
    )
    assert res3.carried_over_task_ids == ()
    assert all(t.status == PlanTaskStatus.PENDING.value for t in svc.list_tasks(repo.id, snap.id, res3.revision_id))


# ======================================================================
# 5. Boundary Non-Mutation Proof (Decisions, Strategies & Phase 7)
# ======================================================================


def test_plan_persistence_never_mutates_decisions_strategies_or_phase7(db_session):
    repo, snap, selected = _seed_snapshot_with_selected_strategies(db_session)
    decs_before = {
        d.id: (d.decision_outcome, d.status, d.updated_at)
        for d in db_session.scalars(select(EngineeringDecision)).all()
    }
    strats_before = {
        s.id: (s.selection_status, s.status, s.updated_at)
        for s in db_session.scalars(select(RemediationStrategy)).all()
    }
    props_before = db_session.scalars(select(RemediationProposal)).all()
    vals_before = db_session.scalars(select(RemediationValidation)).all()
    audits_before = db_session.scalars(select(RemediationAudit)).all()
    assert len(props_before) == 0

    svc = RemediationPlanService(db_session)
    res = svc.compose_and_persist(
        repo.id,
        snap.id,
        selected_strategy_ids=[s.id for s in selected],
        plan_scope=PlanScope.SNAPSHOT_BUNDLE,
    )
    assert res.plan_id

    decs_after = {
        d.id: (d.decision_outcome, d.status, d.updated_at)
        for d in db_session.scalars(select(EngineeringDecision)).all()
    }
    strats_after = {
        s.id: (s.selection_status, s.status, s.updated_at)
        for s in db_session.scalars(select(RemediationStrategy)).all()
    }
    assert decs_before == decs_after
    assert strats_before == strats_after
    assert len(db_session.scalars(select(RemediationProposal)).all()) == 0
    assert len(db_session.scalars(select(RemediationValidation)).all()) == len(vals_before)
    assert len(db_session.scalars(select(RemediationAudit)).all()) == len(audits_before)


def test_transaction_rollback_and_outer_session_boundary(db_session):
    repo, snap, selected = _seed_snapshot_with_selected_strategies(db_session)
    svc = RemediationPlanService(db_session)

    # Caller-owned outer transaction (`commit=False`) does not prematurely commit!
    with db_session.begin_nested() as sp:
        res = svc.compose_and_persist(
            repo.id,
            snap.id,
            selected_strategy_ids=[selected[0].id],
            commit=False,
        )
        assert res.plan_id
        sp.rollback()

    # Rolled-back savepoint leaves zero plan rows persisted
    assert len(db_session.scalars(select(RemediationPlan)).all()) == 0
    assert len(db_session.scalars(select(RemediationPlanRevision)).all()) == 0
    assert len(db_session.scalars(select(RemediationPlanTask)).all()) == 0


def test_failure_injection_mid_persistence_rolls_back_atomically(db_session, monkeypatch):
    repo, snap, selected = _seed_snapshot_with_selected_strategies(db_session)
    svc = RemediationPlanService(db_session)

    def _boom(*args, **kwargs):
        raise RuntimeError("Simulated mid-transaction failure during lifecycle event flush")

    monkeypatch.setattr(RemediationPlanService, "_append_plan_event", _boom)

    with pytest.raises(RuntimeError, match="Simulated mid-transaction failure"):
        svc.compose_and_persist(
            repo.id,
            snap.id,
            selected_strategy_ids=[selected[0].id],
        )

    assert len(db_session.scalars(select(RemediationPlan)).all()) == 0
    assert len(db_session.scalars(select(RemediationPlanRevision)).all()) == 0
    assert len(db_session.scalars(select(RemediationPlanDecision)).all()) == 0
    assert len(db_session.scalars(select(RemediationPlanStrategy)).all()) == 0
    assert len(db_session.scalars(select(RemediationPlanTask)).all()) == 0
    assert len(db_session.scalars(select(RemediationPlanValidationGate)).all()) == 0
    assert len(db_session.scalars(select(RemediationPlanLifecycleEvent)).all()) == 0


def test_database_constraints_block_cross_revision_and_cross_decision_corruption(db_session):
    repo, snap, selected = _seed_snapshot_with_selected_strategies(db_session)
    action_strats = [s for s in selected if s.requires_code_modification]
    strat_a = action_strats[0]
    svc = RemediationPlanService(db_session)

    res1 = svc.compose_and_persist(repo.id, snap.id, selected_strategy_ids=[strat_a.id])
    plan, rev1 = svc.get_plan(repo.id, snap.id, res1.plan_id)
    tasks_r1 = svc.list_tasks(repo.id, snap.id, rev1.id)
    gates_r1 = svc.list_validation_gates(repo.id, snap.id, rev1.id)

    res2 = svc.create_revision(
        repo.id,
        snap.id,
        plan.id,
        revision_reason="Create rev2 for cross-revision FK tests.",
        carry_over_completed_tasks=False,
    )
    tasks_r2 = svc.list_tasks(repo.id, snap.id, res2.revision_id)
    other_dec = next(
        d
        for d in db_session.scalars(
            select(EngineeringDecision).where(
                EngineeringDecision.repository_id == repo.id,
                EngineeringDecision.snapshot_id == snap.id,
                EngineeringDecision.id != strat_a.engineering_decision_id,
            )
        ).all()
    )

    # 1. Cross-revision task dependency MUST fail DB FK constraint
    db_session.add(
        RemediationPlanTaskDependency(
            id=str(uuid.uuid4()),
            plan_revision_id=res2.revision_id,
            plan_id=plan.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            upstream_task_id=tasks_r1[0].id,
            downstream_task_id=tasks_r2[0].id,
            dependency_type="blocking",
            dependency_rationale="Cross-revision illegal edge",
            created_at=datetime.now(timezone.utc),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # 2. Gate primary_task_id pointing across revisions MUST fail DB FK constraint
    db_session.add(
        RemediationPlanValidationGate(
            id=str(uuid.uuid4()),
            plan_revision_id=res2.revision_id,
            plan_id=plan.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            gate_key="f" * 64,
            gate_category="unit_test",
            requirement_level="required",
            status="pending",
            title="Cross-rev gate",
            description="Illegal primary_task_id cross revision",
            check_target="src/auth.py",
            failure_behavior="block_completion",
            primary_task_id=tasks_r1[0].id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # 3. Strategy attaching unrelated decision not in revision MUST fail fk_rem_plan_strat_dec_rev
    db_session.add(
        RemediationPlanStrategy(
            id=str(uuid.uuid4()),
            plan_revision_id=res2.revision_id,
            plan_id=plan.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            remediation_strategy_id=strat_a.id,
            engineering_decision_id=other_dec.id,
            strategy_key=strat_a.strategy_key,
            strategy_code=strat_a.strategy_code,
            strategy_category=strat_a.strategy_category,
            strategy_policy_version=strat_a.policy_version,
            created_at=datetime.now(timezone.utc),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # 4. Task & Gate audit events referencing task/gate across revisions MUST fail DB FK constraint
    db_session.add(
        RemediationPlanTaskLifecycleEvent(
            id=str(uuid.uuid4()),
            task_id=tasks_r1[0].id,
            plan_revision_id=res2.revision_id,
            plan_id=plan.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            sequence_no=99,
            previous_state="pending",
            new_state="cancelled",
            transition_reason="Illegal cross-rev task event",
            actor_id="tester",
            actor_type="human",
            created_at=datetime.now(timezone.utc),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    db_session.add(
        RemediationPlanGateEvent(
            id=str(uuid.uuid4()),
            gate_id=gates_r1[0].id,
            plan_revision_id=res2.revision_id,
            plan_id=plan.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            sequence_no=99,
            previous_state="pending",
            new_state="skipped",
            transition_reason="Illegal cross-rev gate event",
            actor_id="tester",
            actor_type="human",
            created_at=datetime.now(timezone.utc),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_carry_over_edge_cases_and_conditional_gate_completion(db_session):
    repo, snap, selected = _seed_snapshot_with_selected_strategies(db_session)
    action_strat = next(s for s in selected if s.requires_code_modification)
    svc = RemediationPlanService(db_session)
    human = PlanActorContext(actor_id="engineer:dana", actor_type="human")

    res1 = svc.compose_and_persist(repo.id, snap.id, selected_strategy_ids=[action_strat.id])
    plan, rev1 = svc.get_plan(repo.id, snap.id, res1.plan_id)
    t1 = svc.list_tasks(repo.id, snap.id, rev1.id)[0]
    gates1 = svc.list_validation_gates(repo.id, snap.id, rev1.id)

    t1 = svc.transition_task_status(
        repo.id, snap.id, t1.id, new_status=PlanTaskStatus.IN_PROGRESS, reason="Work", actor=human
    )
    t1 = svc.transition_task_status(
        repo.id,
        snap.id,
        t1.id,
        new_status=PlanTaskStatus.COMPLETED,
        reason="Done",
        actor=human,
        completion_attestation=TaskCompletionAttestation(
            criteria_satisfied=tuple(t1.completion_criteria_json),
            evidence_refs=("ev-1",),
            summary="Verified cleanly.",
        ),
    )
    for g in gates1:
        svc.transition_gate_status(
            repo.id,
            snap.id,
            g.id,
            new_status=PlanGateStatus.PASSED,
            reason="Passed",
            actor=human,
            validation_evidence=_mk_trusted_evidence(),
        )

    # Case A: Changed completion criteria in catalog -> carry-over MUST be refused (stays pending)
    base_tpl = DEFAULT_PLAN_TASK_CATALOG.require_for_strategy(action_strat.strategy_code)[0]
    changed_criteria_catalog = PlanTaskCatalog(
        (
            base_tpl.model_copy(
                update={"completion_criteria": ("New stricter criterion not previously satisfied.",)}
            ),
        )
    )
    res_crit = svc.create_revision(
        repo.id,
        snap.id,
        plan.id,
        revision_reason="Stricter completion criteria requires fresh verification.",
        task_catalog=changed_criteria_catalog,
        carry_over_completed_tasks=True,
    )
    assert res_crit.carried_over_task_ids == ()
    assert svc.list_tasks(repo.id, snap.id, res_crit.revision_id)[0].status == PlanTaskStatus.PENDING.value

    # Case B: Changed validation requirement category -> carry-over MUST be refused
    changed_gate_catalog = PlanTaskCatalog(
        (
            base_tpl.model_copy(
                update={
                    "validation_gate_categories": base_tpl.validation_gate_categories
                    + (PlanGateCategory.PERFORMANCE_BENCHMARK,)
                }
            ),
        )
    )
    res_gate_chg = svc.create_revision(
        repo.id,
        snap.id,
        plan.id,
        revision_reason="Added new benchmark gate requirement.",
        task_catalog=changed_gate_catalog,
        carry_over_completed_tasks=True,
    )
    assert res_gate_chg.carried_over_task_ids == ()

    # Case C: Conditional gate skipped allows completion, whereas required gate skipped blocks
    g_req = svc.list_validation_gates(repo.id, snap.id, res_gate_chg.revision_id)[0]
    cond_gate = RemediationPlanValidationGate(
        id=str(uuid.uuid4()),
        plan_revision_id=res_gate_chg.revision_id,
        plan_id=plan.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        gate_key="c" * 64,
        gate_category="performance_benchmark",
        requirement_level=GateRequirementLevel.CONDITIONAL.value,
        status=PlanGateStatus.PENDING.value,
        title="Conditional perf check",
        description="Only needed for hot paths.",
        check_target="src/auth.py",
        failure_behavior="block_completion",
    )
    db_session.add(cond_gate)
    db_session.commit()

    # Transition conditional gate to skipped cleanly -> allowed; required gate skipped -> blocks completion
    svc.transition_gate_status(
        repo.id,
        snap.id,
        cond_gate.id,
        new_status=PlanGateStatus.SKIPPED,
        reason="Condition not triggered.",
        actor=human,
    )
    plan_refreshed, _ = svc.get_plan(repo.id, snap.id, plan.id)
    svc.transition_plan_status(
        repo.id,
        snap.id,
        plan.id,
        new_status=PlanStatus.APPROVED,
        reason="Approved",
        actor=human,
        approval_attestation=PlanApprovalAttestation(approver=human, rationale="Approved cleanly"),
    )
    svc.transition_plan_status(
        repo.id,
        snap.id,
        plan.id,
        new_status=PlanStatus.IN_PROGRESS,
        reason="Started",
        actor=human,
    )
    for g in svc.list_validation_gates(repo.id, snap.id, res_gate_chg.revision_id):
        if g.id == cond_gate.id:
            continue
        if g.id == g_req.id:
            svc.transition_gate_status(
                repo.id,
                snap.id,
                g.id,
                new_status=PlanGateStatus.SKIPPED,
                reason="Skipping required gate must still prevent completion",
                actor=human,
            )
        else:
            svc.transition_gate_status(
                repo.id,
                snap.id,
                g.id,
                new_status=PlanGateStatus.PASSED,
                reason="Passed",
                actor=human,
                validation_evidence=_mk_trusted_evidence(),
            )
    for task_item in svc.list_tasks(repo.id, snap.id, res_gate_chg.revision_id):
        task_item = svc.transition_task_status(
            repo.id, snap.id, task_item.id, new_status=PlanTaskStatus.IN_PROGRESS, reason="Go", actor=human
        )
        svc.transition_task_status(
            repo.id,
            snap.id,
            task_item.id,
            new_status=PlanTaskStatus.COMPLETED,
            reason="Done",
            actor=human,
            completion_attestation=TaskCompletionAttestation(
                criteria_satisfied=tuple(task_item.completion_criteria_json),
                evidence_refs=("ev-done",),
                summary="Done.",
            ),
        )
    with pytest.raises(ConflictError, match="remain unresolved"):
        svc.transition_plan_status(
            repo.id,
            snap.id,
            plan.id,
            new_status=PlanStatus.COMPLETED,
            reason="Skipped required gate should block completion",
            actor=human,
        )


def test_bounded_performance_realistic_plan_sizes(db_session):
    repo, snap, selected = _seed_snapshot_with_selected_strategies(db_session)
    action_strat = next(s for s in selected if s.requires_code_modification)
    svc = RemediationPlanService(db_session)

    # 1. Small single-strategy plan
    t0 = time.perf_counter()
    res_small = svc.compose_and_persist(repo.id, snap.id, selected_strategy_ids=[action_strat.id])
    small_persist_ms = (time.perf_counter() - t0) * 1000.0

    # 2. Large near-limit valid plan (25 tasks * 3 gates = 75 <= MAX_PLAN_GATES=80)
    base_tpl = DEFAULT_PLAN_TASK_CATALOG.require_for_strategy(action_strat.strategy_code)[0]
    large_templates = tuple(
        base_tpl.model_copy(
            update={
                "template_code": f"TPL-PERF-{i:02d}",
                "title_template": f"Perf step {i:02d} on {{target}}",
            }
        )
        for i in range(25)
    )
    large_catalog = PlanTaskCatalog(large_templates)

    t1 = time.perf_counter()
    res_large = svc.compose_and_persist(
        repo.id,
        snap.id,
        selected_strategy_ids=[action_strat.id],
        policy_version="perf-25",
        task_catalog=large_catalog,
    )
    large_persist_ms = (time.perf_counter() - t1) * 1000.0
    assert res_large.tasks_count == 25
    assert res_large.gates_count == 25 * len(base_tpl.validation_gate_categories)

    # 3. Verify MAX_PLAN_GATES (>80) blocks cleanly with CONFLICT_GATE_LIMIT_EXCEEDED rather than crashing
    three_cats = (
        PlanGateCategory.UNIT_TEST,
        PlanGateCategory.STATIC_ANALYSIS,
        PlanGateCategory.SECURITY_SCAN,
    )
    oversized_gate_templates = tuple(
        base_tpl.model_copy(
            update={
                "template_code": f"TPL-GATE-OVER-{i:02d}",
                "title_template": f"Over-gate step {i:02d} on {{target}}",
                "validation_gate_categories": three_cats,
            }
        )
        for i in range(30)
    )
    res_blocked = svc.compose_and_persist(
        repo.id,
        snap.id,
        selected_strategy_ids=[action_strat.id],
        policy_version="perf-gate-over",
        task_catalog=PlanTaskCatalog(oversized_gate_templates),
    )
    assert res_blocked.status == PlanStatus.BLOCKED.value
    assert res_blocked.tasks_count == 0
    assert any(
        c.conflict_code == "CONFLICT_GATE_LIMIT_EXCEEDED"
        for c in svc.list_conflicts(repo.id, snap.id, res_blocked.revision_id)
    )

    t2 = time.perf_counter()
    _plan, _rev = svc.get_plan(repo.id, snap.id, res_large.plan_id)
    _tasks = svc.list_tasks(repo.id, snap.id, res_large.revision_id)
    _deps = svc.list_dependencies(repo.id, snap.id, res_large.revision_id)
    _gates = svc.list_validation_gates(repo.id, snap.id, res_large.revision_id)
    retrieval_ms = (time.perf_counter() - t2) * 1000.0

    # Sanity bound assertions (non-arbitrary generous thresholds to detect O(N^2)/regression hangs)
    assert len(_tasks) == 25
    assert len(_gates) == 25 * len(base_tpl.validation_gate_categories)
    assert small_persist_ms < 5000.0
    assert large_persist_ms < 10000.0
    assert retrieval_ms < 5000.0
    print(
        f"\n[PERF] small_persist={small_persist_ms:.2f}ms "
        f"large_25_tasks_75_gates_persist={large_persist_ms:.2f}ms "
        f"retrieval={retrieval_ms:.2f}ms"
    )

