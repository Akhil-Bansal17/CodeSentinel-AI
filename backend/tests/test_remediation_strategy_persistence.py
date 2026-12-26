"""Database Persistence, Ownership, Selection, Supersession & Phase 7 Immutability Tests (Phase 5.5.2b)."""

from datetime import datetime, timezone
import uuid

import pytest
from sqlalchemy import create_engine, select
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
    RemediationStrategyService,
    RiskAssessmentService,
    RootCauseAnalyzer,
    StrategyActorContext,
    StrategyEligibilityTier,
    StrategySelectionStatus,
    StrategyStatus,
)


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_snapshot_with_decision(
    db,
    *,
    name_prefix: str = "strat-repo",
    add_proposal: bool = False,
):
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
        rule_name="Eval",
        category="SECURITY",
        severity="CRITICAL",
        confidence="HIGH",
        title="Unsafe eval",
        description="eval usage",
        file_path="src/auth.py",
        start_line=10,
        evidence_summary="eval(x)",
        fingerprint=f"fp-{uuid.uuid4().hex}",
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
        advisory_id="GHSA-552b",
        ecosystem="pypi",
        package_name="urllib3",
        resolved_version="1.26.4",
        remediation_version="1.26.18",
        affected_range="<1.26.18",
        severity="CRITICAL",
        manifest_path="requirements.txt",
        evidence_summary="Leak",
        fingerprint=f"fpv-{uuid.uuid4().hex}",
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
                "internal_edges": [{"source_path": "src/api.py", "target_path": "src/auth.py", "specifier": "src.auth", "line_number": 3}],
                "external_edges": [{"source_path": "src/auth.py", "target_path": "urllib3", "specifier": "urllib3", "line_number": 1}],
                "cycles": [{"id": "c1", "modules": ["src/auth.py", "src/api.py"], "length": 2}],
            }
        },
    )
    av = ArchitectureViolation(
        id=str(uuid.uuid4()),
        architecture_run_id=arch.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="ARCH-1",
        policy_id="layers",
        source_module="src/auth.py",
        target_module="src/api.py",
        edge_specifier="src.api",
        line_number=8,
        violated_boundary="auth -> api",
        description="Cycle",
        remediation="Decouple",
        severity="HIGH",
        confidence="HIGH",
        fingerprint=f"fpav-{uuid.uuid4().hex}",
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
        content="def check_auth(): eval(x)",
        content_hash="a" * 64,
        chunk_fingerprint="b" * 64,
    )
    items = [repo, snap, rf1, rf2, arun, finding, drun, dep, vuln, arch, av, idx, chunk]
    if add_proposal:
        prop = RemediationProposal(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            finding_id=finding.id,
            finding_type="STATIC_ANALYSIS",
            remediation_rule_id="FIX-PYSEC001-LITERAL-EVAL",
            status="VALIDATED",
            file_path="src/auth.py",
            original_content_hash="1" * 64,
            target_content_hash="2" * 64,
            start_line=10,
            end_line=10,
            original_code_snippet="eval(x)",
            proposed_code_snippet="ast.literal_eval(x)",
            unified_diff="--- a/src/auth.py\n+++ b/src/auth.py\n",
            rationale="Deterministic safe eval replacement",
            confidence="HIGH",
            risk_level="LOW",
        )
        val = RemediationValidation(
            id=str(uuid.uuid4()),
            proposal_id=prop.id,
            check_id="CHK1",
            check_name="AST Syntax",
            status="PASSED",
            explanation="Valid Python AST",
        )
        audit = RemediationAudit(
            id=str(uuid.uuid4()),
            proposal_id=prop.id,
            repository_id=repo.id,
            action="PROPOSAL_CREATED",
            actor="user",
            details_json={"status": "VALIDATED"},
        )
        items.extend([prop, val, audit])

    db.add_all(items)
    db.commit()

    IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
    CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True)
    RootCauseAnalyzer(db).analyze_snapshot(repo.id, snap.id, persist=True)
    ImpactAnalysisService(db).analyze_snapshot(repo.id, snap.id, persist=True)
    RiskAssessmentService(db).assess_snapshot(repo.id, snap.id, persist=True)
    EngineeringDecisionService(db).evaluate_snapshot(repo.id, snap.id, persist=True)
    return repo, snap


def test_strategy_persistence_idempotency_policy_version_and_phase7_immutability(db_session):
    repo, snap = _seed_snapshot_with_decision(db_session, add_proposal=True)
    svc = RemediationStrategyService(db_session)

    # First persisted evaluation
    res1, _ = svc.evaluate_and_persist(repo.id, snap.id, persist=True)
    assert res1.decisions_considered >= 3
    assert res1.viable_strategies_count >= 3
    assert res1.rejected_cross_scope_count == 0

    rows_v1, total_v1 = svc.list_strategies(repo.id, snap.id, policy_version="1.0.0")
    assert total_v1 == res1.viable_strategies_count + res1.rejected_strategies_count
    assert any(r["is_primary_recommendation"] for r in rows_v1)
    # Primary recommendation does NOT equal human selection
    assert all(r["selection_status"] != StrategySelectionStatus.SELECTED.value for r in rows_v1)

    # Identical reevaluation creates ZERO duplicates and preserves IDs
    res2, _ = svc.evaluate_and_persist(repo.id, snap.id, persist=True)
    rows_v1_after, total_v1_after = svc.list_strategies(repo.id, snap.id, policy_version="1.0.0")
    assert total_v1_after == total_v1
    assert {r["id"] for r in rows_v1_after} == {r["id"] for r in rows_v1}

    # Newer policy version coexists without modifying v1.0.0 rows
    res_v2, _ = svc.evaluate_and_persist(repo.id, snap.id, policy_version="2.0.0", persist=True)
    assert res_v2.viable_strategies_count == res1.viable_strategies_count
    _, total_v1_still = svc.list_strategies(repo.id, snap.id, policy_version="1.0.0")
    _, total_v2 = svc.list_strategies(repo.id, snap.id, policy_version="2.0.0")
    assert total_v1_still == total_v1
    assert total_v2 == total_v1

    # Phase 7 records remain completely untouched (read-only compatibility only)
    props = db_session.scalars(select(RemediationProposal)).all()
    assert len(props) == 1
    assert props[0].status == "VALIDATED"
    assert len(db_session.scalars(select(RemediationAudit)).all()) == 1


def test_human_selection_rejection_group_exclusivity_and_survival_across_reeval(db_session):
    repo, snap = _seed_snapshot_with_decision(db_session)
    svc = RemediationStrategyService(db_session)
    svc.evaluate_and_persist(repo.id, snap.id, persist=True)

    rows, _ = svc.list_strategies(repo.id, snap.id)
    # Find dependency mutually exclusive pair (STRAT-DEP-TARGETED-UPGRADE vs STRAT-DEP-REPLACEMENT)
    dep_rows = [r for r in rows if r["strategy_code"].startswith("STRAT-DEP-")]
    assert len(dep_rows) >= 2
    s_upgrade = next(r for r in dep_rows if r["strategy_code"] == "STRAT-DEP-TARGETED-UPGRADE")
    s_replace = next(r for r in dep_rows if r["strategy_code"] == "STRAT-DEP-REPLACEMENT")
    assert s_upgrade["selection_group_key"] == s_replace["selection_group_key"]

    # Persisted rejected-unsafe strategy cannot be selected
    unsafe_persisted = next(
        (r for r in rows if r["eligibility_tier"] == StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value),
        None,
    )
    if unsafe_persisted is not None:
        with pytest.raises(EntityValidationError):
            svc.select_strategy(repo.id, snap.id, unsafe_persisted["id"], rationale="Should fail")

    # Complementary eligible strategy in a separate group (e.g. containment or regression test)
    comp_row = next(
        r
        for r in rows
        if r["selection_group_key"] != s_upgrade["selection_group_key"]
        and r["eligibility_tier"] != StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value
    )

    actor = StrategyActorContext(actor_id="system:security_reviewer", actor_type="system")
    sel_upgrade = svc.select_strategy(
        repo.id, snap.id, s_upgrade["id"], actor=actor, rationale="Minimal non-breaking upgrade."
    )
    assert sel_upgrade["selection_status"] == StrategySelectionStatus.SELECTED.value
    assert sel_upgrade["selection_actor_id"] == "system:security_reviewer"
    assert sel_upgrade["selection_rationale"] == "Minimal non-breaking upgrade."
    assert sel_upgrade["selected_at"] is not None

    # Complementary selection succeeds simultaneously cleanly!
    sel_comp = svc.select_strategy(
        repo.id, snap.id, comp_row["id"], actor=actor, rationale="Required verification suite."
    )
    assert sel_comp["selection_status"] == StrategySelectionStatus.SELECTED.value

    # Selecting another candidate in SAME mutually exclusive group raises ConflictError (never silent overwrite!)
    with pytest.raises(ConflictError):
        svc.select_strategy(repo.id, snap.id, s_replace["id"], actor=actor, rationale="Attempt override.")

    # Rejecting a viable strategy preserves record and rationale
    rej_replace = svc.reject_strategy(
        repo.id, snap.id, s_replace["id"], actor=actor, reason="Adapter rewrite too risky this sprint."
    )
    assert rej_replace["selection_status"] == StrategySelectionStatus.REJECTED_BY_ACTOR.value
    assert rej_replace["human_rejection_reason"] == "Adapter rewrite too risky this sprint."

    # Rejected-by-actor strategy cannot be selected
    with pytest.raises(ConflictError):
        svc.select_strategy(repo.id, snap.id, s_replace["id"], actor=actor, rationale="Try anyway")

    # Re-evaluation preserves both human selection and human rejection!
    res_reeval, _ = svc.evaluate_and_persist(repo.id, snap.id, persist=True)
    assert res_reeval.preserved_human_decisions_count >= 3
    after_upgrade = svc.get_strategy(repo.id, snap.id, s_upgrade["id"])
    after_replace = svc.get_strategy(repo.id, snap.id, s_replace["id"])
    assert after_upgrade["selection_status"] == StrategySelectionStatus.SELECTED.value
    assert after_upgrade["selection_rationale"] == "Minimal non-breaking upgrade."
    assert after_replace["selection_status"] == StrategySelectionStatus.REJECTED_BY_ACTOR.value
    assert after_replace["human_rejection_reason"] == "Adapter rewrite too risky this sprint."


def test_db_check_constraint_scope_isolation_and_supersession_rules(db_session):
    repo_a, snap_a = _seed_snapshot_with_decision(db_session, name_prefix="repo-a")
    repo_b, snap_b = _seed_snapshot_with_decision(db_session, name_prefix="repo-b")
    svc = RemediationStrategyService(db_session)
    svc.evaluate_and_persist(repo_a.id, snap_a.id, persist=True)
    svc.evaluate_and_persist(repo_b.id, snap_b.id, persist=True)

    rows_a, _ = svc.list_strategies(repo_a.id, snap_a.id)
    rows_b, _ = svc.list_strategies(repo_b.id, snap_b.id)

    # Cross-repo / cross-snapshot retrieval & decision rejection
    with pytest.raises(NotFoundError):
        svc.list_strategies(repo_a.id, snap_b.id)
    with pytest.raises(NotFoundError):
        svc.get_strategy(repo_a.id, snap_a.id, rows_b[0]["id"])
    dec_b = db_session.scalar(
        select(EngineeringDecision).where(EngineeringDecision.repository_id == repo_b.id)
    )
    with pytest.raises(NotFoundError):
        svc.evaluate_and_persist(repo_a.id, snap_a.id, engineering_decision_id=dec_b.id)

    # Database CheckConstraint blocks selecting an unsafe/rejected strategy even directly in SQL
    unsafe_row = RemediationStrategy(
        id=str(uuid.uuid4()),
        repository_id=repo_a.id,
        snapshot_id=snap_a.id,
        engineering_decision_id=rows_a[0]["engineering_decision_id"],
        strategy_key="f" * 64,
        strategy_code="STRAT-TEST-UNSAFE",
        strategy_category="direct_defect_correction",
        eligibility_tier=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
        status=StrategyStatus.ACTIVE.value,
        selection_status=StrategySelectionStatus.SELECTED.value,
        selection_group_key="selgrp:bad",
        title="Bad",
        technical_description="Bad desc",
        proposed_approach="Bad",
        expected_outcome="Bad",
        scope_tier="symbol",
        suitability_tier="unsuitable",
        complexity_tier="low",
        regression_risk_tier="high",
        reversibility_tier="easily_reversible",
        confidence_score=0.2,
        confidence_tier="low",
        policy_id="strategy_policy",
        policy_version="1.0.0",
        taxonomy_version="1.0.0",
        last_evaluated_at=datetime.now(timezone.utc),
    )
    db_session.add(unsafe_row)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Valid supersession preserves historical selection & rejects cycles / cross-scope
    dep_rows = [r for r in rows_a if r["strategy_code"].startswith("STRAT-DEP-")]
    s1 = next(r for r in dep_rows if r["strategy_code"] == "STRAT-DEP-TARGETED-UPGRADE")
    s2 = next(r for r in dep_rows if r["strategy_code"] == "STRAT-DEP-REPLACEMENT")

    # Select s1 first
    svc.select_strategy(repo_a.id, snap_a.id, s1["id"], rationale="Initial pick")

    # Cross-scope supersession rejected cleanly
    with pytest.raises(NotFoundError):
        svc.supersede_strategy(repo_a.id, snap_a.id, s1["id"], rows_b[0]["id"], reason="Cross-repo")
    # Self-supersession rejected
    with pytest.raises(EntityValidationError):
        svc.supersede_strategy(repo_a.id, snap_a.id, s1["id"], s1["id"], reason="Self")

    # Valid supersession s1 -> s2 preserves s1 selection_status='selected' & frees group slot for s2!
    sup = svc.supersede_strategy(repo_a.id, snap_a.id, s1["id"], s2["id"], reason="Upstream breaking change")
    assert sup["status"] == StrategyStatus.SUPERSEDED.value
    assert sup["superseded_by_strategy_id"] == s2["id"]
    assert sup["selection_status"] == StrategySelectionStatus.SELECTED.value
    assert sup["selection_rationale"] == "Initial pick"

    # Repeated identical supersession is idempotent
    sup_again = svc.supersede_strategy(repo_a.id, snap_a.id, s1["id"], s2["id"], reason="Upstream breaking change")
    assert sup_again["status"] == StrategyStatus.SUPERSEDED.value

    # Selecting superseded strategy raises ConflictError; selecting s2 succeeds because s1 is superseded!
    with pytest.raises(ConflictError):
        svc.select_strategy(repo_a.id, snap_a.id, s1["id"])
    sel_s2 = svc.select_strategy(repo_a.id, snap_a.id, s2["id"], rationale="Replacement approved")
    assert sel_s2["selection_status"] == StrategySelectionStatus.SELECTED.value

    # Cycle check: attempting to supersede s2 -> s1 (or invalid target status) raises EntityValidationError
    with pytest.raises(EntityValidationError):
        svc.supersede_strategy(repo_a.id, snap_a.id, s2["id"], s1["id"], reason="Cycle attempt")

    # Re-evaluation never resurrects superseded s1
    svc.evaluate_and_persist(repo_a.id, snap_a.id, persist=True)
    s1_after = svc.get_strategy(repo_a.id, snap_a.id, s1["id"])
    assert s1_after["status"] == StrategyStatus.SUPERSEDED.value
    assert s1_after["selection_status"] == StrategySelectionStatus.SELECTED.value
