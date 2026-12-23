"""Comprehensive Unit, Negative, Prioritization, Reconciliation, API, and Lifecycle tests for Phase 5.4."""

from datetime import datetime, timezone
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import get_db
from backend.app.core.exceptions import NotFoundError
from backend.app.main import app
from backend.app.models import (
    AnalysisFinding,
    AnalysisRun,
    ArchitectureRun,
    ArchitectureViolation,
    Base,
    CodeChunk,
    CodeIndexRun,
    CodebaseHealthAssessment,
    DependencyRun,
    DependencyVulnerability,
    ImpactAnalysis,
    ImpactNode,
    IntelligenceRunStatus,
    IntelligenceRunStep,
    IntelligenceStepStatus,
    Job,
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
    IMPACT_METHODOLOGY_VERSION,
    ImpactAnalysisService,
    ImpactClassification,
    ImpactRelationshipClass,
    IntelligenceNormalizationPipeline,
    IntelligenceOrchestratorService,
    RISK_METHODOLOGY_VERSION,
    RiskAssessmentService,
    RiskEvidenceInput,
    RiskScoringPolicy,
    RiskTier,
    RootCauseAnalyzer,
    RootCauseCandidateType,
    RootCauseStatus,
    VerificationStatus,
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


@pytest.fixture
def client(db_session: Session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def _seed_multihop_snapshot(db: Session, *, name: str = "impact-risk-repo"):
    """Seed multi-hop architecture chain: urllib3 -> auth -> session -> api -> worker (depth > 3 test) + cycle + contextual file."""
    now = datetime.now(timezone.utc)
    repo = Repository(
        id=str(uuid.uuid4()),
        name=name,
        source_type="local",
        source_identifier=f"/workspace/{name}",
        status="completed",
    )
    snap = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        status="completed",
        branch="main",
        commit_sha="ir54sha",
        started_at=now,
        completed_at=now,
        file_count=5,
        source_file_count=4,
        total_lines_of_code=300,
    )
    files = [
        RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/auth/token_service.py", file_name="token_service.py", extension=".py", language="Python", category="source"),
        RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/core/session.py", file_name="session.py", extension=".py", language="Python", category="source"),
        RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/api/routes.py", file_name="routes.py", extension=".py", language="Python", category="source"),
        RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/workers/job_runner.py", file_name="job_runner.py", extension=".py", language="Python", category="source"),
        RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/utils/helper.py", file_name="helper.py", extension=".py", language="Python", category="source"),
        RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="requirements.txt", file_name="requirements.txt", extension=".txt", language="Text", category="config"),
    ]

    arun = AnalysisRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        findings_count=4,
    )
    f_auth_sec = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="SEC-JWT-01",
        rule_name="Weak token verification",
        category="SECURITY",
        severity="CRITICAL",
        confidence="HIGH",
        title="Token signature bypass",
        description="Signature accepted without validation",
        file_path="src/auth/token_service.py",
        start_line=22,
        evidence_summary="decode(verify=False)",
        fingerprint=f"fp-sec-{uuid.uuid4().hex}",
    )
    f_auth_cc = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="CC-HIGH-01",
        rule_name="High cyclomatic complexity",
        category="COMPLEXITY",
        severity="HIGH",
        confidence="HIGH",
        title="High complexity in verify_token",
        description="Deep branches",
        file_path="src/auth/token_service.py",
        start_line=18,
        evidence_summary="cc=20",
        fingerprint=f"fp-cc-{uuid.uuid4().hex}",
    )
    f_ctx_1 = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="STYLE-1",
        rule_name="Style note 1",
        category="MAINTAINABILITY",
        severity="LOW",
        confidence="MEDIUM",
        title="Missing docstring 1",
        description="Helper 1",
        file_path="src/utils/helper.py",
        start_line=2,
        evidence_summary="def a()",
        fingerprint=f"fp-ctx1-{uuid.uuid4().hex}",
    )
    f_ctx_2 = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="STYLE-2",
        rule_name="Style note 2",
        category="MAINTAINABILITY",
        severity="LOW",
        confidence="MEDIUM",
        title="Missing docstring 2",
        description="Helper 2",
        file_path="src/utils/helper.py",
        start_line=10,
        evidence_summary="def b()",
        fingerprint=f"fp-ctx2-{uuid.uuid4().hex}",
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
        advisory_id="GHSA-urllib3-54",
        ecosystem="pypi",
        package_name="urllib3",
        resolved_version="1.26.4",
        affected_range="<1.26.18",
        severity="CRITICAL",
        manifest_path="requirements.txt",
        evidence_summary="HTTP smuggling risk",
        fingerprint=f"fp-vuln-{uuid.uuid4().hex}",
    )

    # Architecture graph with 4-hop chain + cycle so we verify depth cap & cycle breaking
    arch_run = ArchitectureRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        modules_analyzed=5,
        cycles_count=1,
        violations_count=1,
        summary_json={
            "graph": {
                "modules": {
                    "src/auth/token_service.py": {"path": "src/auth/token_service.py", "language": "Python"},
                    "src/core/session.py": {"path": "src/core/session.py", "language": "Python"},
                    "src/api/routes.py": {"path": "src/api/routes.py", "language": "Python"},
                    "src/workers/job_runner.py": {"path": "src/workers/job_runner.py", "language": "Python"},
                    "src/utils/helper.py": {"path": "src/utils/helper.py", "language": "Python"},
                },
                "internal_edges": [
                    {"source_path": "src/core/session.py", "target_path": "src/auth/token_service.py", "specifier": "src.auth.token_service", "line_number": 4},
                    {"source_path": "src/api/routes.py", "target_path": "src/core/session.py", "specifier": "src.core.session", "line_number": 8},
                    {"source_path": "src/workers/job_runner.py", "target_path": "src/api/routes.py", "specifier": "src.api.routes", "line_number": 12},
                    # Reverse cycle edge back to session
                    {"source_path": "src/auth/token_service.py", "target_path": "src/core/session.py", "specifier": "src.core.session", "line_number": 14},
                ],
                "external_edges": [
                    {"source_path": "src/auth/token_service.py", "target_path": "urllib3", "specifier": "urllib3", "line_number": 1},
                ],
                "cycles": [
                    {"id": "scc-auth-session", "modules": ["src/auth/token_service.py", "src/core/session.py"], "length": 2},
                ],
            }
        },
    )
    arch_viol = ArchitectureViolation(
        id=str(uuid.uuid4()),
        architecture_run_id=arch_run.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="ARCH-CYCLE-1",
        policy_id="layers",
        source_module="src/auth/token_service.py",
        target_module="src/core/session.py",
        edge_specifier="src.core.session",
        line_number=22,
        violated_boundary="auth -> session",
        description="Circular dependency between auth and session",
        remediation="Break import cycle",
        severity="HIGH",
        confidence="HIGH",
        fingerprint=f"fp-av-{uuid.uuid4().hex}",
    )

    idx_run = CodeIndexRun(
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
        index_run_id=idx_run.id,
        relative_path="src/auth/token_service.py",
        file_name="token_service.py",
        language="Python",
        chunk_index=0,
        chunk_type="function",
        symbol_name="verify_token",
        symbol_type="function",
        start_line=15,
        end_line=45,
        content="def verify_token(): ...",
        content_hash="a" * 64,
        chunk_fingerprint="b" * 64,
    )
    health = CodebaseHealthAssessment(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        analysis_run_id=arun.id,
        dependency_run_id=drun.id,
        architecture_run_id=arch_run.id,
        overall_score=54.0,
        status="completed",
        dimensions_json={
            "security_posture": {"name": "Security Posture", "status": "CRITICAL", "score": 40.0, "reasons": ["Critical auth issue"]},
            "dependency_risk": {"name": "Dependency Risk", "status": "CRITICAL", "score": 38.0, "reasons": ["Critical CVE"]},
        },
    )

    db.add_all(
        [
            repo,
            snap,
            *files,
            arun,
            f_auth_sec,
            f_auth_cc,
            f_ctx_1,
            f_ctx_2,
            drun,
            dep,
            vuln,
            arch_run,
            arch_viol,
            idx_run,
            chunk,
            health,
        ]
    )
    db.commit()
    return {"repo": repo, "snapshot": snap, "analysis_run": arun}


def test_impact_propagation_multihop_cycles_dedup_and_contextual_restrictions(db_session: Session):
    seeded = _seed_multihop_snapshot(db_session)
    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id

    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo_id, snap_id, persist=True)
    CorrelationEngine(db_session).correlate_snapshot(repo_id, snap_id, persist=True)
    RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)

    imp_res, imp_drafts = ImpactAnalysisService(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    assert imp_res.persisted is True
    assert imp_res.methodology_version == IMPACT_METHODOLOGY_VERSION
    assert imp_res.active_impacts_count >= 4

    # Check dependency origin propagates through urllib3 -> auth -> session -> api.routes (depth <= 3, no cycles infinite loop)
    cands = db_session.scalars(
        select(RootCauseCandidate).where(RootCauseCandidate.snapshot_id == snap_id)
    ).all()
    dep_cand = next(c for c in cands if c.candidate_type == RootCauseCandidateType.DEPENDENCY_ORIGIN.value)
    dep_imp = next(d for d in imp_drafts if d.root_cause_candidate_id == dep_cand.id)

    assert dep_imp.primary_classification == ImpactClassification.DIRECT
    assert dep_imp.max_propagation_depth <= 3
    assert dep_imp.direct_entity_count >= 1
    assert dep_imp.indirect_entity_count >= 2
    assert "does not prove" in dep_imp.blast_radius_summary.reachability_disclaimer.lower()

    node_keys = [n.entity_canonical_key for n in dep_imp.nodes]
    # Unique entity keys (no duplicate node inflation despite cyclic edges)
    assert len(node_keys) == len(set(node_keys))
    # Every path preserves strict relationship classification
    for path in dep_imp.impact_paths:
        assert path.propagation_depth <= 3
        for step in path.steps:
            assert step.relationship_classification in ImpactRelationshipClass

    # Contextual evidence_gap candidate MUST NOT propagate inferred dependency impact!
    gap_cand = next(c for c in cands if c.candidate_type == RootCauseCandidateType.EVIDENCE_GAP.value)
    gap_imp = next(d for d in imp_drafts if d.root_cause_candidate_id == gap_cand.id)
    assert gap_imp.primary_classification == ImpactClassification.CONTEXTUAL
    assert gap_imp.direct_entity_count == 0
    assert gap_imp.indirect_entity_count == 0
    for n in gap_imp.nodes:
        assert n.impact_classification in (ImpactClassification.CONTEXTUAL, ImpactClassification.UNKNOWN)
        assert n.relationship_classification == ImpactRelationshipClass.UNKNOWN_RELATIONSHIP


def test_risk_tiers_factors_confidence_separation_dedup_and_prioritization():
    """Verify RiskScoringPolicy across tiers, unknown factors, contradictions, and duplicate deduplication."""
    ev_crit = RiskEvidenceInput(
        evidence_id="e1",
        evidence_role="primary_support",
        source_engine="dependency_analysis",
        source_record_type="DependencyVulnerability",
        evidence_category="dependency_vulnerability",
        severity="critical",
        metadata={"advisory_id": "GHSA-1"},
        is_independent=True,
    )
    ev_dup = RiskEvidenceInput(
        evidence_id="e2",
        evidence_role="secondary_support",
        source_engine="dependency_analysis",
        source_record_type="DependencyVulnerability",
        evidence_category="dependency_vulnerability",
        severity="critical",
        metadata={"advisory_id": "GHSA-1"},
        is_independent=False,
    )
    ev_contra = RiskEvidenceInput(
        evidence_id="e3",
        evidence_role="contradicting",
        source_engine="codebase_health",
        source_record_type="HealthDimension",
        evidence_category="health_observation",
        severity="info",
        metadata={"fingerprint": "contra-1"},
        is_independent=True,
    )

    # 1. Critical well-verified risk with blast radius
    r_crit = RiskScoringPolicy.assess_candidate(
        repository_id="repo-1",
        snapshot_id="snap-1",
        intelligence_run_id="run-1",
        candidate_id="cand-1",
        candidate_type=RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
        candidate_title="Critical urllib3 CVE",
        verification_status=VerificationStatus.INDEPENDENTLY_VERIFIED.value,
        rca_confidence_score=0.90,
        missing_evidence=[],
        alternative_hypotheses=[],
        evidence_inputs=[ev_crit],
        impact_summary={"id": "imp-1", "primary_classification": "direct", "direct_entity_count": 3, "indirect_entity_count": 5},
        has_verified_import_edge=True,
    )
    assert r_crit.risk_tier == RiskTier.CRITICAL
    assert r_crit.risk_magnitude_score is not None and r_crit.risk_magnitude_score >= 0.76
    assert r_crit.risk_confidence_score >= 0.70
    assert r_crit.methodology_version == RISK_METHODOLOGY_VERSION

    # 2. Duplicate warning must NOT increase risk magnitude or confidence
    r_dup = RiskScoringPolicy.assess_candidate(
        repository_id="repo-1",
        snapshot_id="snap-1",
        intelligence_run_id="run-1",
        candidate_id="cand-1",
        candidate_type=RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
        candidate_title="Critical urllib3 CVE",
        verification_status=VerificationStatus.INDEPENDENTLY_VERIFIED.value,
        rca_confidence_score=0.90,
        missing_evidence=[],
        alternative_hypotheses=[],
        evidence_inputs=[ev_crit, ev_dup],
        impact_summary={"id": "imp-1", "primary_classification": "direct", "direct_entity_count": 3, "indirect_entity_count": 5},
        has_verified_import_edge=True,
    )
    assert r_dup.risk_magnitude_score == r_crit.risk_magnitude_score
    assert r_dup.metadata["duplicates_removed"] == 1

    # 3. Unverified candidate with missing impact -> confidence separated and stays lower
    r_unverif = RiskScoringPolicy.assess_candidate(
        repository_id="repo-1",
        snapshot_id="snap-1",
        intelligence_run_id="run-1",
        candidate_id="cand-2",
        candidate_type=RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
        candidate_title="Unverified critical warning",
        verification_status=VerificationStatus.UNVERIFIED.value,
        rca_confidence_score=0.35,
        missing_evidence=["Call path unverified"],
        alternative_hypotheses=[{"relative_support": "plausible"}],
        evidence_inputs=[ev_crit],
        impact_summary=None,
        has_verified_import_edge=False,
    )
    assert r_unverif.risk_tier != RiskTier.CRITICAL  # Unverified cannot falsely claim Critical
    assert r_unverif.risk_confidence_score < r_crit.risk_confidence_score
    assert "impact_magnitude" in [f.factor_id for f in r_unverif.contributing_factors if not f.is_known]

    # 4. Contradicted signal penalizes magnitude, confidence, and blocks Critical
    r_contra = RiskScoringPolicy.assess_candidate(
        repository_id="repo-1",
        snapshot_id="snap-1",
        intelligence_run_id="run-1",
        candidate_id="cand-3",
        candidate_type=RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
        candidate_title="Contradicted CVE",
        verification_status=VerificationStatus.CONTRADICTED.value,
        rca_confidence_score=0.40,
        missing_evidence=[],
        alternative_hypotheses=[],
        evidence_inputs=[ev_crit, ev_contra],
        impact_summary={"id": "imp-1", "primary_classification": "direct", "direct_entity_count": 2, "indirect_entity_count": 1},
        has_verified_import_edge=True,
    )
    assert r_contra.risk_tier != RiskTier.CRITICAL
    assert r_contra.risk_confidence_score < r_crit.risk_confidence_score
    assert any(f.factor_id == "contradiction_penalty" and f.contribution < 0 for f in r_contra.contributing_factors)

    # 5. Insufficient evidence + no severity + no impact -> UNASSESSED
    r_unassessed = RiskScoringPolicy.assess_candidate(
        repository_id="repo-1",
        snapshot_id="snap-1",
        intelligence_run_id="run-1",
        candidate_id="cand-4",
        candidate_type=RootCauseCandidateType.EVIDENCE_GAP.value,
        candidate_title="Co-location gap",
        verification_status=VerificationStatus.UNVERIFIED.value,
        rca_confidence_score=0.20,
        missing_evidence=["Missing AST links"],
        alternative_hypotheses=[],
        evidence_inputs=[],
        impact_summary=None,
        has_verified_import_edge=False,
    )
    assert r_unassessed.risk_tier == RiskTier.UNASSESSED
    assert r_unassessed.risk_magnitude_score is None
    assert r_crit.priority_score > r_unverif.priority_score > r_unassessed.priority_score


def test_negative_rejected_root_cause_excluded_and_isolation_enforced(db_session: Session):
    seeded = _seed_multihop_snapshot(db_session, name="neg-54-repo")
    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id

    other_repo = Repository(
        id=str(uuid.uuid4()),
        name="other-54-repo",
        source_type="local",
        source_identifier="/workspace/other-54-repo",
        status="completed",
    )
    db_session.add(other_repo)
    db_session.commit()

    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo_id, snap_id, persist=True)
    CorrelationEngine(db_session).correlate_snapshot(repo_id, snap_id, persist=True)
    RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)

    # Mark one candidate REJECTED before running Impact/Risk
    first_cand = db_session.scalars(
        select(RootCauseCandidate).where(RootCauseCandidate.snapshot_id == snap_id)
    ).first()
    assert first_cand is not None
    first_cand.status = RootCauseStatus.REJECTED.value
    first_cand.verification_status = VerificationStatus.UNVERIFIED.value
    db_session.commit()

    imp_res, _ = ImpactAnalysisService(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    risk_res, _ = RiskAssessmentService(db_session).assess_snapshot(repo_id, snap_id, persist=True)
    assert imp_res.skipped_rejected_root_causes >= 1
    assert risk_res.active_assessments_count == imp_res.active_impacts_count

    # Cross-repo access raises NotFoundError
    with pytest.raises(NotFoundError):
        ImpactAnalysisService(db_session).list_impacts(other_repo.id, snap_id)
    with pytest.raises(NotFoundError):
        RiskAssessmentService(db_session).list_risks(other_repo.id, snap_id)


def test_obsolete_reconciliation_for_impact_and_risk(db_session: Session):
    seeded = _seed_multihop_snapshot(db_session, name="obsolete-54-repo")
    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id

    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo_id, snap_id, persist=True)
    CorrelationEngine(db_session).correlate_snapshot(repo_id, snap_id, persist=True)
    RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    ImpactAnalysisService(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    RiskAssessmentService(db_session).assess_snapshot(repo_id, snap_id, persist=True)

    # Mark root causes obsolete -> Impact and Risk must cleanly mark obsolete without deleting history
    for c in db_session.scalars(select(RootCauseCandidate).where(RootCauseCandidate.snapshot_id == snap_id)).all():
        c.status = RootCauseStatus.OBSOLETE.value
    db_session.commit()

    imp2, _ = ImpactAnalysisService(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    risk2, _ = RiskAssessmentService(db_session).assess_snapshot(repo_id, snap_id, persist=True)
    assert imp2.active_impacts_count == 0
    assert imp2.reconciled_obsolete_count >= 4
    assert risk2.active_assessments_count == 0
    assert risk2.reconciled_obsolete_count >= 4


def test_phase54_rest_apis_and_orchestrator_end_to_end(client: TestClient, db_session: Session):
    seeded = _seed_multihop_snapshot(db_session, name="api-54-repo")
    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id
    now = datetime.now(timezone.utc)

    job = Job(
        id=str(uuid.uuid4()),
        job_type="analysis.static",
        status="succeeded",
        repository_id=repo_id,
        progress_percent=100,
        current_stage="completed",
        started_at=now,
        completed_at=now,
    )
    irun = RepositoryIntelligenceRun(
        id=str(uuid.uuid4()),
        repository_id=repo_id,
        snapshot_id=snap_id,
        status=IntelligenceRunStatus.RUNNING.value,
        progress_percent=85,
        current_stage="core_intelligence",
        requested_capabilities_json=["analysis.static"],
        started_at=now,
    )
    step = IntelligenceRunStep(
        id=str(uuid.uuid4()),
        intelligence_run_id=irun.id,
        capability="analysis.static",
        job_id=job.id,
        execution_order=1,
        stage_group="core_intelligence",
        status=IntelligenceStepStatus.RUNNING.value,
        depends_on_json=[],
    )
    db_session.add_all([job, irun, step])
    db_session.commit()

    # Orchestrator reconcile_run triggers Phases 5.1 -> 5.2 -> 5.3 -> 5.4 automatically!
    reconciled = IntelligenceOrchestratorService(db_session).reconcile_run(irun.id)
    assert reconciled.status == IntelligenceRunStatus.SUCCEEDED.value

    # 1. Impact snapshot list & filters
    imp_resp = client.get(f"/api/v1/repositories/{repo_id}/snapshots/{snap_id}/impact")
    assert imp_resp.status_code == 200
    imp_json = imp_resp.json()
    assert imp_json["total"] >= 4
    first_imp = imp_json["items"][0]

    imp_filtered = client.get(
        f"/api/v1/repositories/{repo_id}/snapshots/{snap_id}/impact",
        params={"impact_classification": "direct", "entity_type": "module"},
    )
    assert imp_filtered.status_code == 200
    assert len(imp_filtered.json()["items"]) >= 1

    # 2. Impact detail & root-cause-scoped impact
    imp_det = client.get(
        f"/api/v1/repositories/{repo_id}/snapshots/{snap_id}/impact/{first_imp['id']}"
    )
    assert imp_det.status_code == 200
    assert imp_det.json()["id"] == first_imp["id"]

    rc_imp = client.get(
        f"/api/v1/repositories/{repo_id}/snapshots/{snap_id}/root-causes/{first_imp['root_cause_candidate_id']}/impact"
    )
    assert rc_imp.status_code == 200
    assert rc_imp.json()["id"] == first_imp["id"]

    # 3. Prioritized risks list & rank invariant
    risk_resp = client.get(f"/api/v1/repositories/{repo_id}/snapshots/{snap_id}/risks/prioritized")
    assert risk_resp.status_code == 200
    risk_json = risk_resp.json()
    assert risk_json["total"] >= 4
    ranks = [r["priority_rank"] for r in risk_json["items"]]
    assert ranks == sorted(ranks)
    first_risk = risk_json["items"][0]

    # 4. Risk detail & run-scoped routes
    r_det = client.get(
        f"/api/v1/repositories/{repo_id}/snapshots/{snap_id}/risks/{first_risk['id']}"
    )
    assert r_det.status_code == 200
    assert len(r_det.json()["contributing_factors"]) >= 5

    run_imp = client.get(f"/api/v1/intelligence-runs/{irun.id}/impact")
    assert run_imp.status_code == 200
    assert run_imp.json()["total"] == imp_json["total"]

    run_risk = client.get(f"/api/v1/intelligence-runs/{irun.id}/risks")
    assert run_risk.status_code == 200
    assert run_risk.json()["total"] == risk_json["total"]

    # 5. Cross-repo 404 isolation
    bad_req = client.get(f"/api/v1/repositories/wrong-repo/snapshots/{snap_id}/risks")
    assert bad_req.status_code == 404
