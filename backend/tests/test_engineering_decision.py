"""Comprehensive Unit, Policy, Identity, Isolation, and Persistence tests for Phase 5.5.1."""

from datetime import datetime, timezone
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.exceptions import NotFoundError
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
    EngineeringDecision,
    IntelligenceEvidence,
    RemediationProposal,
    Repository,
    RepositoryDependency,
    RepositoryFile,
    RepositorySnapshot,
    RootCauseCandidate,
    RootCauseEvidence,
)
from backend.app.services.intelligence import (
    CorrelationEngine,
    DecisionActorContext,
    DecisionConfidenceTier,
    DecisionEvaluationInput,
    DecisionImpactSnapshot,
    DecisionOutcome,
    DecisionPolicy,
    DecisionStatus,
    EngineeringDecisionService,
    ExistingRemediationContext,
    ImpactAnalysisService,
    IntelligenceNormalizationPipeline,
    RiskAssessmentService,
    RootCauseAnalyzer,
    RootCauseCandidateType,
    RootCauseEvidenceRole,
    RootCauseStatus,
    VerificationStatus,
    build_decision_key,
    derive_decision_id,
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


def _mk_policy_input(**overrides) -> DecisionEvaluationInput:
    defaults = dict(
        repository_id="repo-1",
        snapshot_id="snap-1",
        intelligence_run_id="run-1",
        root_cause_candidate_id="cand-1",
        candidate_type=RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
        candidate_title="Critical urllib3 vulnerability",
        candidate_status=RootCauseStatus.SUPPORTED.value,
        verification_status=VerificationStatus.INDEPENDENTLY_VERIFIED.value,
        rca_confidence_score=0.90,
        evidence_chain_steps=3,
        competing_hypotheses_count=1,
        has_strong_or_plausible_alternative=False,
        supporting_evidence_ids=["ev-1", "ev-2"],
        contradicting_evidence_ids=[],
        missing_information=[],
        provenance_verified_count=2,
        provenance_total_count=2,
        risk_assessment_id="risk-1",
        risk_tier="critical",
        risk_magnitude_score=0.86,
        risk_confidence_score=0.85,
        source_max_severity="critical",
        unknown_risk_factors=[],
        priority_rank=1,
        impact=DecisionImpactSnapshot(
            impact_analysis_id="imp-1",
            primary_classification="direct",
            verified_direct_components=2,
            verified_indirect_components=2,
            inferred_or_unverified_reach=0,
            contextual_associations=0,
            affected_modules_count=3,
            affected_dependencies_count=1,
            max_propagation_depth=2,
            path_reliability_score=0.88,
            has_impact_assessment=True,
        ),
        remediation_context=ExistingRemediationContext(),
    )
    defaults.update(overrides)
    return DecisionEvaluationInput(**defaults)


def test_decision_policy_all_core_scenarios():
    # 1. Strongly supported root cause with critical/high risk -> action_required
    d_action = DecisionPolicy.evaluate(_mk_policy_input())
    assert d_action.decision_outcome == DecisionOutcome.ACTION_REQUIRED
    assert d_action.confidence_tier == DecisionConfidenceTier.HIGH
    assert d_action.metadata["auto_authorization_granted"] is False
    assert any(r.rule_id == "DEC-RULE-D5-VERIFIED-HIGH-RISK" for r in d_action.decision_reasons)

    # 2. Unverified root cause EVEN WITH critical/high risk -> investigation_required
    d_unverif = DecisionPolicy.evaluate(
        _mk_policy_input(
            verification_status=VerificationStatus.UNVERIFIED.value,
            risk_tier="critical",
            risk_confidence_score=0.35,
        )
    )
    assert d_unverif.decision_outcome == DecisionOutcome.INVESTIGATION_REQUIRED
    assert d_unverif.confidence_score < d_action.confidence_score

    # 3. High risk with missing/insufficient impact assessment -> never auto-approved
    d_missing_impact = DecisionPolicy.evaluate(
        _mk_policy_input(
            risk_tier="high",
            impact=DecisionImpactSnapshot(has_impact_assessment=False),
        )
    )
    assert d_missing_impact.decision_outcome == DecisionOutcome.INVESTIGATION_REQUIRED
    assert "Impact analysis record is unavailable" in " ".join(d_missing_impact.missing_information)

    # 4. Contradictory evidence overrides actionability -> investigation_required
    d_contra = DecisionPolicy.evaluate(
        _mk_policy_input(
            verification_status=VerificationStatus.CONTRADICTED.value,
            contradicting_evidence_ids=["ev-contra-1", "ev-contra-2"],
        )
    )
    assert d_contra.decision_outcome == DecisionOutcome.INVESTIGATION_REQUIRED
    assert set(d_contra.contradicting_evidence_ids) == {"ev-contra-1", "ev-contra-2"}

    # 5. Multiple competing hypotheses on medium/partial risk -> investigation_required
    d_alts = DecisionPolicy.evaluate(
        _mk_policy_input(
            risk_tier="medium",
            verification_status=VerificationStatus.EVIDENCE_SUPPORTED.value,
            has_strong_or_plausible_alternative=True,
            competing_hypotheses_count=2,
        )
    )
    assert d_alts.decision_outcome == DecisionOutcome.INVESTIGATION_REQUIRED
    assert any("alternative hypothesis" in u.lower() for u in d_alts.uncertainty_factors)

    # 6. Low risk with meaningful verified impact -> monitor (and discloses impacted components)
    d_low_impact = DecisionPolicy.evaluate(
        _mk_policy_input(
            risk_tier="low",
            risk_magnitude_score=0.28,
            source_max_severity="low",
            impact=DecisionImpactSnapshot(
                impact_analysis_id="imp-low",
                primary_classification="direct",
                verified_direct_components=1,
                verified_indirect_components=2,
                has_impact_assessment=True,
            ),
        )
    )
    assert d_low_impact.decision_outcome == DecisionOutcome.MONITOR
    assert any("3 component(s)" in r.statement for r in d_low_impact.decision_reasons)

    # 7. Standard low risk -> monitor
    d_monitor = DecisionPolicy.evaluate(
        _mk_policy_input(
            risk_tier="low",
            risk_magnitude_score=0.22,
            source_max_severity="low",
            impact=DecisionImpactSnapshot(
                impact_analysis_id="imp-small",
                primary_classification="direct",
                verified_direct_components=1,
                verified_indirect_components=0,
                has_impact_assessment=True,
            ),
        )
    )
    assert d_monitor.decision_outcome == DecisionOutcome.MONITOR

    # 8. Contextual gap / unassessed risk / missing provenance -> insufficient_evidence
    d_gap = DecisionPolicy.evaluate(
        _mk_policy_input(
            candidate_type=RootCauseCandidateType.EVIDENCE_GAP.value,
            risk_tier="unassessed",
            risk_magnitude_score=None,
            verification_status=VerificationStatus.UNVERIFIED.value,
        )
    )
    assert d_gap.decision_outcome == DecisionOutcome.INSUFFICIENT_EVIDENCE

    d_bad_prov = DecisionPolicy.evaluate(
        _mk_policy_input(provenance_verified_count=1, provenance_total_count=2)
    )
    assert d_bad_prov.decision_outcome == DecisionOutcome.INSUFFICIENT_EVIDENCE

    # 9. Verified informational benign finding with 0 blast radius -> no_action
    d_no_action = DecisionPolicy.evaluate(
        _mk_policy_input(
            risk_tier="low",
            risk_magnitude_score=0.10,
            source_max_severity="info",
            impact=DecisionImpactSnapshot(
                impact_analysis_id="imp-0",
                primary_classification="contextual",
                verified_direct_components=0,
                verified_indirect_components=0,
                inferred_or_unverified_reach=0,
                has_impact_assessment=True,
            ),
        )
    )
    assert d_no_action.decision_outcome == DecisionOutcome.NO_ACTION

    # 10. Existing Phase 7 APPLIED remediation on same snapshot -> monitor awaiting verification scan
    d_applied = DecisionPolicy.evaluate(
        _mk_policy_input(
            remediation_context=ExistingRemediationContext(
                proposals_found=1,
                applied_count=1,
                proposal_ids=["prop-1"],
                summary="Applied patch waiting for re-scan.",
            )
        )
    )
    assert d_applied.decision_outcome == DecisionOutcome.MONITOR
    assert d_applied.existing_remediation_context.applied_count == 1


def _seed_full_chain_snapshot(db: Session, *, name: str = "decision-repo"):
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
        commit_sha="dec551sha",
        started_at=now,
        completed_at=now,
        file_count=3,
        source_file_count=2,
        total_lines_of_code=120,
    )
    rf1 = RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/auth.py", file_name="auth.py", extension=".py", language="Python", category="source")
    rf2 = RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/api.py", file_name="api.py", extension=".py", language="Python", category="source")
    rf_req = RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="requirements.txt", file_name="requirements.txt", extension=".txt", language="Text", category="config")

    arun = AnalysisRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, findings_count=2)
    f1 = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="PYSEC001",
        rule_name="Dangerous eval",
        category="SECURITY",
        severity="CRITICAL",
        confidence="HIGH",
        title="Use of eval()",
        description="Avoid eval()",
        file_path="src/auth.py",
        start_line=12,
        evidence_summary="eval(x)",
        fingerprint=f"fp-1-{uuid.uuid4().hex}",
    )
    f2 = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="CC-01",
        rule_name="Complexity",
        category="COMPLEXITY",
        severity="HIGH",
        confidence="HIGH",
        title="Complex auth handler",
        description="Deep branches",
        file_path="src/auth.py",
        start_line=14,
        evidence_summary="cc=19",
        fingerprint=f"fp-2-{uuid.uuid4().hex}",
    )
    drun = DependencyRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, dependencies_discovered=1, vulnerabilities_count=1)
    dep = RepositoryDependency(id=str(uuid.uuid4()), dependency_run_id=drun.id, repository_id=repo.id, snapshot_id=snap.id, manifest_path="requirements.txt", ecosystem="pypi", package_name="urllib3", original_package_name="urllib3", resolved_version="1.26.4", parser_name="requirements_parser")
    vuln = DependencyVulnerability(id=str(uuid.uuid4()), dependency_run_id=drun.id, dependency_id=dep.id, repository_id=repo.id, snapshot_id=snap.id, advisory_id="GHSA-dec-1", ecosystem="pypi", package_name="urllib3", resolved_version="1.26.4", affected_range="<1.26.18", severity="CRITICAL", manifest_path="requirements.txt", evidence_summary="Leak", fingerprint=f"fp-v-{uuid.uuid4().hex}")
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
    av = ArchitectureViolation(id=str(uuid.uuid4()), architecture_run_id=arch.id, repository_id=repo.id, snapshot_id=snap.id, rule_id="ARCH-1", policy_id="layers", source_module="src/auth.py", target_module="src/api.py", edge_specifier="src.api", line_number=8, violated_boundary="auth -> api", description="Cycle", remediation="Extract", severity="HIGH", confidence="HIGH", fingerprint=f"fp-av-{uuid.uuid4().hex}")
    idx = CodeIndexRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, chunk_count=1, files_indexed=1)
    chunk = CodeChunk(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, index_run_id=idx.id, relative_path="src/auth.py", file_name="auth.py", language="Python", chunk_index=0, chunk_type="function", symbol_name="check_auth", symbol_type="function", start_line=5, end_line=25, content="def check_auth(): pass", content_hash="a" * 64, chunk_fingerprint="b" * 64)
    health = CodebaseHealthAssessment(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, analysis_run_id=arun.id, dependency_run_id=drun.id, architecture_run_id=arch.id, overall_score=50.0, status="completed", dimensions_json={"security_posture": {"name": "Security", "status": "CRITICAL", "score": 35.0, "reasons": ["Critical"]}, "dependency_risk": {"name": "Deps", "status": "CRITICAL", "score": 40.0, "reasons": ["Critical"]}})

    # Also attach a read-only VALIDATED Phase 7 RemediationProposal for f1
    prop = RemediationProposal(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        finding_id=f1.id,
        finding_type="STATIC_ANALYSIS",
        remediation_rule_id="FIX-PYSEC001-LITERAL-EVAL",
        status="VALIDATED",
        file_path="src/auth.py",
        original_content_hash="h1",
        target_content_hash="h2",
        start_line=12,
        end_line=12,
        original_code_snippet="eval(x)",
        proposed_code_snippet="ast.literal_eval(x)",
        unified_diff="--- a\n+++ b\n",
        rationale="Safe literal_eval",
        confidence="HIGH",
        risk_level="LOW",
    )

    db.add_all([repo, snap, rf1, rf2, rf_req, arun, f1, f2, drun, dep, vuln, arch, av, idx, chunk, health, prop])
    db.commit()

    IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
    CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True)
    RootCauseAnalyzer(db).analyze_snapshot(repo.id, snap.id, persist=True)
    ImpactAnalysisService(db).analyze_snapshot(repo.id, snap.id, persist=True)
    RiskAssessmentService(db).assess_snapshot(repo.id, snap.id, persist=True)
    return repo, snap, f1, prop


def test_decision_persistence_idempotency_policy_version_and_snapshot_isolation(db_session: Session):
    repo, snap, _, prop = _seed_full_chain_snapshot(db_session)

    # 1. Evaluate snapshot & verify deterministic persistence + Phase 7 proposal read-only context
    res1, drafts1 = EngineeringDecisionService(db_session).evaluate_snapshot(repo.id, snap.id, persist=True)
    assert res1.persisted is True
    assert res1.active_decisions_count >= 3
    assert res1.policy_version == "1.0.0"

    # Proposal must remain untouched (VALIDATED, not auto-approved or modified)
    db_session.refresh(prop)
    assert prop.status == "VALIDATED"

    # Idempotent reprocessing with same policy produces exact same IDs and row count
    res_dup, drafts_dup = EngineeringDecisionService(db_session).evaluate_snapshot(repo.id, snap.id, persist=True)
    assert res_dup.active_decisions_count == res1.active_decisions_count
    assert {d.decision_key for d in drafts_dup} == {d.decision_key for d in drafts1}

    # 2. Evaluating under a newer policy version preserves v1.0.0 rows untouched!
    res_v2, _ = EngineeringDecisionService(db_session).evaluate_snapshot(
        repo.id, snap.id, policy_version="2.0.0", persist=True
    )
    assert res_v2.active_decisions_count == res1.active_decisions_count

    v1_items, v1_total = EngineeringDecisionService(db_session).list_decisions(
        repo.id, snap.id, policy_version="1.0.0"
    )
    v2_items, v2_total = EngineeringDecisionService(db_session).list_decisions(
        repo.id, snap.id, policy_version="2.0.0"
    )
    assert v1_total == res1.active_decisions_count
    assert v2_total == res_v2.active_decisions_count
    assert {x["id"] for x in v1_items}.isdisjoint({x["id"] for x in v2_items})

    # 3. Cross-repository & cross-snapshot isolation checks
    other_repo = Repository(
        id=str(uuid.uuid4()),
        name="other-dec-repo",
        source_type="local",
        source_identifier="/workspace/other-dec-repo",
        status="completed",
    )
    snap2 = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        status="completed",
        branch="main",
        commit_sha="snap2sha",
        started_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
    )
    db_session.add_all([other_repo, snap2])
    db_session.commit()

    with pytest.raises(NotFoundError):
        EngineeringDecisionService(db_session).list_decisions(other_repo.id, snap.id)
    with pytest.raises(NotFoundError):
        EngineeringDecisionService(db_session).get_decision(other_repo.id, snap.id, v1_items[0]["id"])

    # Empty newer snapshot produces 0 decisions while historical snapshot decisions stay intact
    res_s2, _ = EngineeringDecisionService(db_session).evaluate_snapshot(repo.id, snap2.id, persist=True)
    assert res_s2.active_decisions_count == 0
    v1_after, _ = EngineeringDecisionService(db_session).list_decisions(repo.id, snap.id, policy_version="1.0.0")
    assert len(v1_after) == res1.active_decisions_count


def test_cross_snapshot_evidence_contamination_rejected_cleanly(db_session: Session):
    """Verify cross-snapshot RootCauseEvidence linkage is rejected and counted explicitly."""
    repo, snap, _, _ = _seed_full_chain_snapshot(db_session, name="cross-snap-guard")
    other_snap = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        status="completed",
        branch="main",
        commit_sha="other",
        started_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
    )
    db_session.add(other_snap)
    db_session.flush()

    bad_ev = IntelligenceEvidence(
        id=str(uuid.uuid4()),
        evidence_key=f"cross-snap-{uuid.uuid4().hex}".ljust(64, "0")[:64],
        repository_id=repo.id,
        snapshot_id=other_snap.id,
        source_engine="static_analysis",
        source_record_type="analysis_finding",
        source_record_id="missing",
        evidence_category="static_finding",
        title="Cross-snapshot leaked evidence",
        description="Should be rejected",
        provenance_json={"link_status": "verified"},
        normalized_at=datetime.now(timezone.utc),
        normalizer_version="1.0.0",
        schema_version="5.1.0",
    )
    cand = db_session.scalars(
        select(RootCauseCandidate).where(RootCauseCandidate.snapshot_id == snap.id)
    ).first()
    assert cand is not None
    bad_link = RootCauseEvidence(
        id=str(uuid.uuid4()),
        root_cause_candidate_id=cand.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        evidence_id=bad_ev.id,
        evidence_role=RootCauseEvidenceRole.PRIMARY_SUPPORT.value,
        support_strength=0.9,
        is_independent=True,
        explanation="Tampered link",
    )
    db_session.add_all([bad_ev, bad_link])
    db_session.commit()

    res, _ = EngineeringDecisionService(db_session).evaluate_snapshot(repo.id, snap.id, persist=True)
    assert res.rejected_cross_scope_count >= 1
    assert build_decision_key(
        repository_id=repo.id,
        snapshot_id=snap.id,
        root_cause_candidate_id=cand.id,
        policy_id="decision_policy",
        policy_version="1.0.0",
    ) != build_decision_key(
        repository_id=repo.id,
        snapshot_id=snap.id,
        root_cause_candidate_id=cand.id,
        policy_id="decision_policy",
        policy_version="2.0.0",
    )
    assert derive_decision_id(
        repository_id=repo.id, snapshot_id=snap.id, decision_key="k1"
    ) == derive_decision_id(repository_id=repo.id, snapshot_id=snap.id, decision_key="k1")
